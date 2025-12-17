"""
AI Object Finder — Improved accuracy + robust, non-stuck bounding boxes

Fix: pressing 's' previously blocked the main loop while waiting for voice input or calibration.
This version moves voice and calibration calls to background threads so the camera loop never freezes
and frames continue to be grabbed, displayed, and processed.

Updated behavior:
- If the estimated distance to the target object is less than or equal to CLOSE_DISTANCE_CM
  (default 40 cm), the system will say:
      "Object detected, target reached."
  then stop tracking and reset the search state.

Controls:
 s : speak/select the target object (voice-only, runs in background)
 r : repeat last nav/distance (obstacle-aware)
 b : toggle proximity-beep mode (optional)
 c : calibrate focal length (voice guided, runs in background)
 q : quit

Run:
 python ai_object_finder_improved_for_blind_fixed_freeze.py --model yolo11n.pt --blind-mode
"""
import argparse
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import speech_recognition as sr
from ultralytics import YOLO

# Optional Windows SAPI TTS
try:
    import win32com.client as wincl
    _speaker = wincl.Dispatch("SAPI.SpVoice")
except Exception:
    _speaker = None

# Optional winsound for simple beeps on Windows
try:
    import winsound
    _have_winsound = True
except Exception:
    _have_winsound = False


def speak(text: str):
    """Speak text via SAPI when available, else print as fallback."""
    print("VOICE:", text)
    if _speaker is not None:
        try:
            _speaker.Speak(text)
        except Exception as e:
            print("TTS error:", e)


def do_beep(freq=1000, ms=80):
    """Play a short beep. If winsound is available (Windows) use it; otherwise speak a short 'beep'."""
    if _have_winsound:
        try:
            winsound.Beep(int(freq), int(ms))
            return
        except Exception:
            pass
    # fallback spoken beep (not ideal but works cross-platform)
    try:
        if _speaker is not None:
            _speaker.Speak("beep")
        else:
            print("BEEP")
    except Exception:
        print("BEEP")


# ------------- Utilities -------------
def safe_div(a, b):
    try:
        return a / b
    except Exception:
        return None


def distance_finder(focal_length, real_width, width_in_frame):
    if not focal_length or not real_width or not width_in_frame:
        return None
    return safe_div(real_width * focal_length, width_in_frame)


# ------------- Camera frame grabber -------------
class FrameGrabber:
    def __init__(self, cap: cv2.VideoCapture):
        self.cap = cap
        self.lock = threading.Lock()
        self.frame = None
        self.stopped = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stopped:
            ret, frame = self.cap.read()
            if not ret or frame is None:
                time.sleep(0.01)
                continue
            with self.lock:
                self.frame = frame.copy()

    def read(self):
        with self.lock:
            if self.frame is None:
                return None
            return self.frame.copy()

    def stop(self):
        self.stopped = True
        self.thread.join(timeout=1.0)


# ------------- Voice input -------------
def get_voice_input(max_attempts=3, timeout=5, phrase_time_limit=4):
    r = sr.Recognizer()
    attempt = 0
    while attempt < max_attempts:
        attempt += 1
        try:
            with sr.Microphone() as source:
                speak("Please say the object you want me to find.")
                print(f"Listening... (attempt {attempt}/{max_attempts})")
                r.adjust_for_ambient_noise(source, duration=0.6)
                audio = r.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
            text = r.recognize_google(audio)
            print("You said:", text)
            return text.lower()
        except sr.UnknownValueError:
            print("Could not understand audio on attempt", attempt)
            speak("I didn't catch that. Please speak again.")
            time.sleep(0.2)
            continue
        except sr.RequestError as e:
            print("Speech API unavailable:", e)
            speak("Speech service unavailable. Please check your internet or try again later.")
            break
        except Exception as e:
            print("Microphone/recognition error:", e)
            speak("Microphone error. Please ensure your microphone is connected and try again.")
            time.sleep(0.2)
            continue
    return ""


# ------------- Tracker helper -------------
def make_tracker():
    # Try CSRT (accurate) then fallback to KCF
    tracker = None
    try:
        tracker = cv2.TrackerCSRT_create()
    except Exception:
        try:
            tracker = cv2.TrackerKCF_create()
        except Exception:
            tracker = None
    return tracker


# ------------- Main app -------------
def main():
    parser = argparse.ArgumentParser(description="AI Object Finder - accuracy + non-stuck boxes")
    parser.add_argument("--model", type=str, default="yolo11n.pt", help="Path to YOLO model")
    parser.add_argument("--cam", type=int, default=1, help="Camera index for cv2.VideoCapture")
    parser.add_argument("--focal", type=float, default=800.0, help="Approx focal length for distance calc")
    parser.add_argument("--conf", type=float, default=0.45, help="Confidence threshold for detection")
    # distance considered "close" / "reached" (40 cm)
    parser.add_argument(
        "--close-cm",
        type=float,
        default=40.0,
        help="Distance (cm) considered 'detected / target reached'"
    )
    parser.add_argument("--no-tts", action="store_true", help="Disable TTS even if available")
    parser.add_argument("--voice-attempts", type=int, default=3, help="Max voice attempts when asking for target")
    parser.add_argument("--blind-mode", action="store_true", help="Blind mode (voice-first).")
    args = parser.parse_args()

    global _speaker
    if args.no_tts:
        _speaker = None

    speak("Loading system. Please wait.")

    try:
        model = YOLO(args.model)
    except Exception as e:
        print("Failed to load YOLO model:", e)
        traceback.print_exc()
        speak("Failed to load YOLO model. Check the model file path and format.")
        return

    if isinstance(model.names, dict):
        classes = [v.lower() for k, v in model.names.items()]
        id_to_name = {int(k): v for k, v in model.names.items()}
    else:
        classes = [str(c).lower() for c in model.names]
        id_to_name = {i: n for i, n in enumerate(model.names)}

    # Known widths in cm
    KNOWN_WIDTHS = {
        "person": 45.0,
        "bottle": 6.0,
        "chair": 40.0,
        "tv": 50.0,
        "laptop": 35.0,
        "cup": 6.0,
        "cell phone": 7.0,
        "phone": 7.0,
    }

    FOCAL_LENGTH = float(args.focal)
    CONFIDENCE_THRESHOLD = float(args.conf)
    CLOSE_DISTANCE_CM = float(args.close_cm)

    cap = cv2.VideoCapture(args.cam, cv2.CAP_DSHOW)
    if not cap.isOpened():
        speak("Failed to open camera. Make sure other apps using the camera are closed.")
        print("Failed to open camera index", args.cam)
        return

    grabber = FrameGrabber(cap)

    # Executor only for detector inference (short tasks)
    executor = ThreadPoolExecutor(max_workers=1)

    inference_future = None
    last_inference_time = 0.0
    INFERENCE_INTERVAL = 0.25  # detector frequency (seconds)

    window_name = "AI Object Finder"
    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)

    # search state
    target = None
    search_start_time = None
    not_found_announced = False
    announced_once = False  # for nav message auto-speak
    suppress_auto_after_reach = False

    # smoothing
    width_history = deque(maxlen=6)

    # tracking
    tracker = None
    tracker_age = 0
    tracker_max_age = 8

    # other boxes storage: list of (box, label, conf, timestamp)
    other_boxes = []
    other_box_ttl = 0.8

    last_detection_box = None
    last_distance_cm = None
    last_nav_msg = None

    blind_mode = args.blind_mode
    proximity_beep_mode = False
    last_beep_time = 0
    beep_interval_min = 0.5
    beep_interval_max = 2.5

    # New concurrency controls so UI remains responsive
    state_lock = threading.Lock()
    selection_in_progress = False  # when set, a background thread is performing voice selection

    speak("System ready. Press S to speak the object.")

    # robust box extraction supporting multiple Ultralytics versions
    def safe_extract_boxes(results):
        all_boxes = []
        try:
            boxes = getattr(results, "boxes", None)
            if boxes is None:
                return all_boxes

            # new-style API: boxes.xyxy/conf/cls tensors
            if hasattr(boxes, "xyxy") and hasattr(boxes, "conf") and hasattr(boxes, "cls"):
                try:
                    xy = boxes.xyxy.cpu().numpy()
                    confs = boxes.conf.cpu().numpy()
                    cls_ids = boxes.cls.cpu().numpy().astype(int)
                    for coords, conf, cid in zip(xy, confs, cls_ids):
                        if np.any(np.isnan(coords)) or np.any(np.isinf(coords)):
                            continue
                        x1, y1, x2, y2 = map(int, coords[:4])
                        label = id_to_name.get(int(cid), str(int(cid)))
                        all_boxes.append((x1, y1, x2, y2, label, float(conf)))
                    return all_boxes
                except Exception:
                    pass

            # fallback: iterate per-box objects
            for box in boxes:
                try:
                    if hasattr(box, "xyxy"):
                        coords = box.xyxy[0].tolist()
                        if any([coords is None, len(coords) < 4]):
                            continue
                        x1, y1, x2, y2 = map(int, coords[:4])
                    else:
                        continue
                    conf = float(getattr(box, "conf", 0.0))
                    cls_id = int(getattr(box, "cls", -1))
                    label = id_to_name.get(cls_id, str(cls_id)) if cls_id >= 0 else str(cls_id)
                    all_boxes.append((x1, y1, x2, y2, label, conf))
                except Exception:
                    continue
        except Exception:
            pass
        return all_boxes

    def infer_frame(frame, current_target_lower):
        try:
            results = model(frame)[0]
            all_boxes = safe_extract_boxes(results)
            best_box = None
            best_conf = 0.0
            if current_target_lower:
                for (x1, y1, x2, y2, label, conf) in all_boxes:
                    if label.lower() == current_target_lower and conf >= CONFIDENCE_THRESHOLD and conf > best_conf:
                        best_box = (x1, y1, x2, y2, label, conf)
                        best_conf = conf
            return {"all_boxes": all_boxes, "best_box": best_box}
        except Exception as e:
            print("Inference error:", e)
            traceback.print_exc()
            return {"all_boxes": [], "best_box": None, "error": str(e)}

    def draw_label_with_bg(img, text, x, y, font=cv2.FONT_HERSHEY_SIMPLEX, scale=0.5, thickness=1):
        (w, h), _ = cv2.getTextSize(text, font, scale, thickness)
        bg_x1 = x
        bg_y1 = y - h - 4
        bg_x2 = x + w + 4
        bg_y2 = y + 4
        bg_x1 = max(0, bg_x1)
        bg_y1 = max(0, bg_y1)
        bg_x2 = min(img.shape[1], bg_x2)
        bg_y2 = min(img.shape[0], bg_y2)
        cv2.rectangle(img, (bg_x1, bg_y1), (bg_x2, bg_y2), (0, 0, 0), -1)
        cv2.putText(img, text, (x + 2, y - 2), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)

    def build_obstacle_aware_nav(target_label, detection_box, target_distance_cm, frame_w):
        """
        Build a navigation message that includes direction to target
        and simple obstacle-avoidance suggestions based on other_boxes.
        """
        if detection_box is None:
            return "I don't see the target right now."

        x1, y1, x2, y2, label, conf = detection_box
        frame_center = frame_w // 2
        center_x = (x1 + x2) // 2
        offset = center_x - frame_center
        dead_zone = max(30, frame_w // 20)

        # Base direction towards the object
        if offset < -dead_zone:
            base_msg = f"{label} is to your left. Turn slightly left and move forward."
        elif offset > dead_zone:
            base_msg = f"{label} is to your right. Turn slightly right and move forward."
        else:
            base_msg = f"{label} is ahead. Move forward."

        if target_distance_cm is not None:
            base_msg += f" Approximately {target_distance_cm:.0f} centimeters away."

        # --- Obstacle avoidance ---
        # Look for obstacles in a central corridor of the view
        blocking_obstacles = []
        corridor_half_width = int(frame_w * 0.20)  # central 40% of the image
        frame_center = frame_w // 2

        for (obox, olabel, oconf, ots) in other_boxes:
            ox1, oy1, ox2, oy2 = obox
            ocx = (ox1 + ox2) // 2
            # Ignore the target itself
            if olabel.lower() == target_label.lower():
                continue
            # Only care about obstacles in front (central corridor)
            if abs(ocx - frame_center) <= corridor_half_width:
                blocking_obstacles.append((obox, olabel, oconf))

        if not blocking_obstacles:
            return base_msg

        # Pick the "closest" by largest width in pixels
        closest_obox, closest_olabel, _ = max(
            blocking_obstacles,
            key=lambda item: item[0][2] - item[0][0]
        )
        ox1, oy1, ox2, oy2 = closest_obox
        ocx = (ox1 + ox2) // 2

        if ocx < frame_center:
            side = "left"
            avoid_side = "right"
        else:
            side = "right"
            avoid_side = "left"

        obstacle_msg = (
            f" There is a {closest_olabel} in your path slightly to your {side}. "
            f"Step a little to your {avoid_side} to go around it, then continue towards the object."
        )

        return base_msg + obstacle_msg

    # calibration routine (can be run in background thread)
    def calibrate_focal():
        nonlocal FOCAL_LENGTH
        speak("Calibration: say the object you will use for calibration.")
        obj_text = get_voice_input(max_attempts=3)
        if not obj_text:
            speak("Calibration cancelled. Couldn't recognize object.")
            return
        obj = None
        for c in classes:
            if c in obj_text or all(w in obj_text.split() for w in c.split()):
                obj = c
                break
        if not obj or obj.lower() not in KNOWN_WIDTHS:
            speak("Calibration object not found in known widths. Calibration cancelled.")
            return
        real_w = KNOWN_WIDTHS[obj.lower()]
        speak(f"Now place the {obj} at a known distance in centimeters and say the distance after the beep.")
        do_beep(1000, 150)
        dist_text = get_voice_input(max_attempts=3)
        if not dist_text:
            speak("Calibration cancelled. Couldn't recognize distance.")
            return
        import re
        nums = re.findall(r"\d+", dist_text)
        if not nums:
            speak("Could not parse the distance. Calibration cancelled.")
            return
        dist_cm = float(nums[0])
        speak("Thank you. Please hold still while I measure the object visually.")
        samples = []
        for _ in range(8):
            f = grabber.read()
            if f is None:
                time.sleep(0.1)
                continue
            res = infer_frame(f, obj.lower())
            b = res.get("best_box")
            if b:
                x1, y1, x2, y2, label, conf = b
                wpx = max(1, x2 - x1)
                samples.append(wpx)
            time.sleep(0.08)
        if not samples:
            speak("Calibration failed: object not reliably detected.")
            return
        avg_wpx = float(sum(samples)) / len(samples)
        new_focal = (avg_wpx * dist_cm) / real_w
        if new_focal <= 0:
            speak("Calibration produced invalid focal length. Cancelled.")
            return
        FOCAL_LENGTH = new_focal
        speak(f"Calibration complete. Updated focal length to {int(FOCAL_LENGTH)}.")

    # background handler for 's' press (non-blocking)
    def background_select_target():
        nonlocal target, search_start_time, selection_in_progress, announced_once, suppress_auto_after_reach, last_detection_box, last_distance_cm, last_nav_msg, width_history, tracker, tracker_age
        with state_lock:
            if selection_in_progress:
                return
            selection_in_progress = True
        try:
            speak("Listening for target object now.")
            target_text = get_voice_input(max_attempts=args.voice_attempts)
            if not target_text:
                speak("I couldn't understand. Press S to try again when ready.")
                return
            obj = None
            words = target_text.split()
            for c in classes:
                c_words = c.split()
                if all(w in words for w in c_words) or all(w in c_words for w in words):
                    obj = c
                    break

            if obj:
                with state_lock:
                    target = obj
                    search_start_time = time.time()
                    announced_once = False
                    suppress_auto_after_reach = False
                    last_detection_box = None
                    last_distance_cm = None
                    last_nav_msg = None
                    width_history.clear()
                    tracker = None
                    tracker_age = 0
                speak(f"Searching for {obj}.")
                print("Searching for:", obj)
            else:
                speak("Object not recognized by the model. Press S to try speaking again.")
        finally:
            with state_lock:
                selection_in_progress = False

    try:
        while True:
            frame = grabber.read()
            if frame is None:
                blank = 255 * np.ones((240, 320, 3), dtype=np.uint8)
                cv2.putText(blank, "Waiting for camera...", (10, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
                cv2.imshow(window_name, blank)
                # allow quitting from this state too
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    speak("Shutting down.")
                    break
                time.sleep(0.01)
                continue

            frame_h, frame_w = frame.shape[:2]
            display = frame.copy()

            key = cv2.waitKey(1) & 0xFF
            if key == ord('q'):
                # graceful exit: just break; cleanup is handled in finally
                speak("Shutting down.")
                break

            if key == ord('s'):
                # start voice selection in a separate daemon thread so main loop isn't blocked
                with state_lock:
                    if not selection_in_progress:
                        t = threading.Thread(target=background_select_target, daemon=True)
                        t.start()
                    else:
                        speak("Already listening for a target. Please wait.")
                continue

            if key == ord('b'):
                proximity_beep_mode = not proximity_beep_mode
                speak("Proximity beep mode on." if proximity_beep_mode else "Proximity beep mode off.")
                continue

            if key == ord('c'):
                # run calibration in background (daemon) to avoid freezing UI and allow immediate shutdown
                t = threading.Thread(target=calibrate_focal, daemon=True)
                t.start()
                continue

            if key == ord('r'):
                if last_detection_box is None and last_nav_msg is None:
                    speak("No detection yet to repeat.")
                else:
                    # Always give: latest distance + obstacle-aware next move
                    if last_detection_box is not None:
                        label = last_detection_box[4]
                        nav_msg = build_obstacle_aware_nav(
                            target_label=label,
                            detection_box=last_detection_box,
                            target_distance_cm=last_distance_cm,
                            frame_w=frame_w,
                        )
                        if last_distance_cm is not None:
                            speak(
                                f"{label}. Latest distance: approximately "
                                f"{last_distance_cm:.0f} centimeters. {nav_msg}"
                            )
                        else:
                            speak(nav_msg)
                        # keep last_nav_msg in sync with what we just said
                        last_nav_msg = nav_msg
                    elif last_nav_msg is not None:
                        # Fallback if we lost the box but still have a message
                        speak(last_nav_msg)
                    else:
                        speak("No distance information available yet.")
                continue

            # run detector periodically
            now = time.time()
            detector_result = None
            cur_target_lower = None
            with state_lock:
                if target:
                    cur_target_lower = target.lower()

            if (inference_future is None or inference_future.done()) and (now - last_inference_time >= INFERENCE_INTERVAL):
                fcopy = frame.copy()
                inference_future = executor.submit(infer_frame, fcopy, cur_target_lower)
                last_inference_time = now

            if inference_future is not None and inference_future.done():
                detector_result = inference_future.result()

            # update tracker
            tracked_box = None
            if tracker is not None:
                try:
                    ok, bbox = tracker.update(frame)
                    if ok:
                        x, y, w, h = map(int, bbox)
                        x1 = x
                        y1 = y
                        x2 = x + w
                        y2 = y + h
                        tracked_box = (x1, y1, x2, y2)
                        tracker_age = 0
                    else:
                        tracker_age += 1
                except Exception:
                    tracker_age += 1

                if tracker_age >= tracker_max_age:
                    tracker = None
                    tracker_age = 0

            # detector corrections and other boxes
            if detector_result is not None:
                all_boxes = detector_result.get("all_boxes", [])
                best_box = detector_result.get("best_box")

                ts = time.time()
                other_boxes = [(b, lbl, conf, t) for (b, lbl, conf, t) in other_boxes if ts - t < other_box_ttl]
                for (x1, y1, x2, y2, label, conf) in all_boxes:
                    other_boxes.append(((x1, y1, x2, y2), label, conf, ts))

                # initialize tracker from detector if missing
                if best_box and tracker is None:
                    try:
                        tr = make_tracker()
                        if tr is not None:
                            x1, y1, x2, y2, label, conf = best_box
                            w = x2 - x1
                            h = y2 - y1
                            tr.init(frame, (x1, y1, w, h))
                            tracker = tr
                            tracker_age = 0
                    except Exception:
                        tracker = None

                # if tracker exists and detector reports very different box, re-init tracker to detector box
                if tracker is not None and best_box:
                    try:
                        if tracked_box is not None:
                            bx = best_box
                            tx1, ty1, tx2, ty2 = tracked_box
                            bx1, by1, bx2, by2 = bx[0], bx[1], bx[2], bx[3]
                            ix1 = max(tx1, bx1)
                            iy1 = max(ty1, by1)
                            ix2 = min(tx2, bx2)
                            iy2 = min(ty2, by2)
                            iw = max(0, ix2 - ix1)
                            ih = max(0, iy2 - iy1)
                            inter = iw * ih
                            a1 = (tx2 - tx1) * (ty2 - ty1)
                            a2 = (bx2 - bx1) * (by2 - by1)
                            union = a1 + a2 - inter if (a1 + a2 - inter) > 0 else 1
                            iou = inter / union
                            if iou < 0.35:
                                tr2 = make_tracker()
                                if tr2 is not None:
                                    bx1, by1, bx2, by2, lab, cf = best_box
                                    tr2.init(frame, (bx1, by1, bx2 - bx1, by2 - by1))
                                    tracker = tr2
                                    tracker_age = 0
                    except Exception:
                        pass

            # draw non-target boxes (fresh)
            for (box, label, conf, ts) in other_boxes:
                x1, y1, x2, y2 = box
                if x2 <= x1 or y2 <= y1:
                    continue
                x1_c = max(0, min(frame_w - 1, x1))
                y1_c = max(0, min(frame_h - 1, y1))
                x2_c = max(0, min(frame_w - 1, x2))
                y2_c = max(0, min(frame_h - 1, y2))
                try:
                    cv2.rectangle(display, (x1_c, y1_c), (x2_c, y2_c), (255, 165, 0), 1)
                    draw_label_with_bg(display, f"{label} {conf:.2f}", x1_c, y1_c)
                except Exception:
                    continue

            # draw tracked box (target)
            if tracked_box is not None:
                x1, y1, x2, y2 = tracked_box
                x1_c = max(0, min(frame_w - 1, x1))
                y1_c = max(0, min(frame_h - 1, y1))
                x2_c = max(0, min(frame_w - 1, x2))
                y2_c = max(0, min(frame_h - 1, y2))
                try:
                    cv2.rectangle(display, (x1_c, y1_c), (x2_c, y2_c), (0, 255, 0), 2)
                except Exception:
                    pass

            # when detector has best_box compute smoothed distance and navigation message
            if detector_result is not None and detector_result.get("best_box"):
                bx = detector_result.get("best_box")
                x1, y1, x2, y2, label, conf = bx
                width_px = max(1, x2 - x1)
                width_history.append(width_px)
                avg_w = float(sum(width_history)) / len(width_history)
                if label.lower() in KNOWN_WIDTHS:
                    last_distance_cm = distance_finder(FOCAL_LENGTH, KNOWN_WIDTHS[label.lower()], avg_w)
                else:
                    last_distance_cm = None

                frame_center = frame_w // 2
                center_x = (x1 + x2) // 2
                offset = center_x - frame_center
                dead_zone = max(30, frame_w // 20)
                if offset < -dead_zone:
                    direction = "left"
                elif offset > dead_zone:
                    direction = "right"
                else:
                    direction = "center"

                if direction == "left":
                    nav_msg = f"{label} is to your left. Turn slightly left."
                elif direction == "right":
                    nav_msg = f"{label} is to your right. Turn slightly right."
                else:
                    nav_msg = f"{label} is ahead. Move forward."

                if last_distance_cm is not None:
                    nav_msg += f" Approximately {last_distance_cm:.0f} centimeters away."

                last_nav_msg = nav_msg
                last_detection_box = (x1, y1, x2, y2, label, conf)

                # --------- KEY BEHAVIOR: distance check + reset logic ---------
                if last_distance_cm is not None and last_distance_cm <= CLOSE_DISTANCE_CM:
                    # This will always fire whenever the estimated distance is <= CLOSE_DISTANCE_CM
                    speak("Object detected, target reached.")
                    print("Object detected, target reached.")
                    with state_lock:
                        target = None
                    search_start_time = None
                    not_found_announced = False
                    announced_once = False
                    suppress_auto_after_reach = True
                    last_nav_msg = None
                    last_detection_box = None
                    last_distance_cm = None
                    width_history.clear()
                    tracker = None
                    tracker_age = 0
                    # Go to next frame with a clean state
                    continue
                # --------------------------------------------------------------

                # Auto-announce navigation message once (if we haven't reached yet)
                if (not announced_once) and (not suppress_auto_after_reach):
                    speak(nav_msg)
                    print("Auto:", nav_msg)
                    announced_once = True

            # proximity beep (rate-limited)
            if proximity_beep_mode and last_distance_cm is not None and tracked_box is not None:
                d = float(last_distance_cm)
                d_clamped = max(20.0, min(2000.0, d))
                ratio = (d_clamped - 20.0) / (2000.0 - 20.0)
                interval = beep_interval_min + ratio * (beep_interval_max - beep_interval_min)
                if time.time() - last_beep_time >= interval:
                    freq = 400 + (1.0 - ratio) * (2000 - 400)
                    do_beep(freq=freq, ms=60)
                    last_beep_time = time.time()

            # HUD (minimal)
            if not blind_mode:
                if target is None:
                    cv2.putText(display, "Press S to speak object", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                                (0, 255, 255), 2)
                else:
                    cv2.putText(display, f"Searching: {target}", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                                (200, 200, 0), 2)

            # show listening overlay when selection in progress
            with state_lock:
                if selection_in_progress:
                    cv2.putText(display, "Listening...", (10, frame_h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                                (0, 255, 0), 2)

            cv2.imshow(window_name, display)

    except KeyboardInterrupt:
        print("Interrupted by user")
    except Exception as e:
        print("Unexpected error:", e)
        traceback.print_exc()
    finally:
        print("Cleaning up...")
        try:
            grabber.stop()
        except Exception:
            pass
        try:
            cap.release()
        except Exception:
            pass
        try:
            # short, non-blocking shutdown of inference executor
            executor.shutdown(wait=False)
        except Exception:
            pass
        try:
            cv2.destroyAllWindows()
        except Exception:
            pass


if __name__ == "__main__":
    main()
