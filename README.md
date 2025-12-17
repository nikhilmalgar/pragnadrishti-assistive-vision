# AI Object Finder for Visually Impaired Navigation

An **AI-powered real-time object detection, tracking, and navigation system** designed to assist visually impaired users using **voice-based interaction and audio guidance**.

This project was developed as a **B.Tech CSE (AI & ML) Major Project**, with emphasis on **real-time performance, system robustness, and accessibility-first design**.

---

## 📌 Problem Statement

Visually impaired individuals face difficulties in:

- Identifying nearby objects
- Understanding object direction and distance
- Navigating safely in indoor environments

Most existing solutions fail due to:

- Camera freezing during voice interaction
- Unstable bounding boxes
- Inaccurate distance estimation
- Poor usability for blind users

---

## 💡 Proposed Solution

The **AI Object Finder** allows a user to:

- Select a target object using voice commands
- Detect the object in real time using a camera
- Track the object continuously for stable navigation
- Estimate the distance to the object
- Receive spoken navigation instructions
- Automatically stop when the target is reached

The system works in **blind mode**, without requiring visual feedback.

---

## 🧠 Key Features

- 🎙️ Voice-based object selection
- 🎯 Real-time object detection using YOLO (Ultralytics)
- 🔄 Continuous object tracking (CSRT / KCF fallback)
- 📏 Monocular distance estimation using focal-length calculation
- 🧵 Multithreaded architecture to prevent camera/UI freezing
- 🔊 Spoken navigation feedback (direction + distance)
- 🚨 Automatic stop when object is reached
- 🛑 Graceful shutdown and error handling

---

## ⚙️ System Architecture (High-Level)

1. Camera continuously captures video frames
2. YOLO performs periodic object detection
3. Tracker maintains bounding box stability between detections
4. Bounding box width is smoothed across frames
5. Distance is calculated using monocular vision
6. Navigation logic generates spoken guidance
7. System resets automatically after target is reached

---

## 🧩 System Flow Chart

![System Flow Chart](images/flow_chart.png)

---

## 🧰 Technology Stack

| Component            | Technology                     |
| -------------------- | ------------------------------ |
| Programming Language | Python                         |
| Object Detection     | YOLO (Ultralytics)             |
| Computer Vision      | OpenCV                         |
| Tracking             | CSRT / KCF                     |
| Voice Input          | SpeechRecognition (Google API) |
| Text-to-Speech       | Windows SAPI                   |
| Concurrency          | Python Multithreading          |
| Numerical Processing | NumPy                          |

---

## 📐 Distance Estimation Formula

The system uses **monocular vision** for distance estimation:

    Distance = (Real Object Width × Focal Length) / Width in Frame

To improve stability:

- Known real-world object widths are predefined
- Bounding box width is averaged across frames

---

## 🎮 Controls

| Key   | Function                       |
| ----- | ------------------------------ |
| **S** | Speak/select target object     |
| **R** | Repeat last navigation message |
| **B** | Toggle proximity beep mode     |
| **C** | Calibrate focal length         |
| **Q** | Quit the application           |

---

## 📁 Project Structure

```
pragnadrishti-assistive-vision/
├── final.py
├── requirements.txt
├── README.md
└── images/
    ├── flow_chart.png
    ├── output1.jpg
    ├── output2.jpg
    └── Vision-Integrated Camera System.jpg
```

---

## 🖥️ Hardware Setup

The system is implemented using:

- Camera mounted on assistive frame / glasses
- Microphone for voice input
- Speaker or earphones for audio feedback
- Laptop (future scope: Raspberry Pi deployment)

### 📸 Hardware Image

![Hardware Setup](images/Vision-Integrated%20Camera%20System.jpg)

---

## 📸 System Outputs

### Object Detection Output

![Output 1](images/output1.jpg)

### Tracking and Navigation Output

![Output 2](images/output2.jpg)

---

## ▶️ Installation & Setup

### 1. Clone the repository

- git clone https://github.com/nikhilmalgar/pragnadrishti-assistive-vision.git
- cd pragnadrishti-assistive-vision

### 2. Create and activate virtual environment

- python -m venv venv
- venv\Scripts\activate

### 3. Install dependencies

- pip install -r requirements.txt

### ▶️ Running the Application

- python final.py --model yolo11n.pt --blind-mode

### 🧪 Example Interaction

- Press S
- Say: “Bottle”
- System response:
- “Bottle is to your left. Move forward. Approximately 60 centimeters away.”
- When close:
- “Object detected, target reached.”

### Future Enhancements

- Depth or stereo vision support
- Embedded deployment (Raspberry Pi)
- Outdoor navigation
- Custom-trained detection models
