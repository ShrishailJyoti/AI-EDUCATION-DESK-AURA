# 🎓 AI Education Desk — AURA Edition

**AI Education Desk** is an all-in-one desktop learning command centre built with Python. It combines a voice-interactive AI assistant (**AURA**), automated quiz generation, interactive English tutoring, and student progress tracking powered by a local SQLite database.

---

## ✨ Key Features

* **🎙️ AURA Voice Assistant:** Speak or type queries to interact with the AI, hear spoken replies, and navigate app modules hands-free via voice commands.
* **🤖 AI Assistant:** Ask study questions and get instant, structured AI explanations.
* **📝 Quiz Master:** Automatically generate Multiple-Choice Questions (MCQs) with detailed answer explanations for practice and revision.
* **🗣️ English Tutor:** Dedicated module for practicing and improving English grammar, vocabulary, and communication.
* **📅 Weekly Tests & Analytics:** Track completed tests, saved AI conversation history, and student performance locally.
* **👥 Students & WhatsApp Integration:** Manage saved student contacts and streamline test updates.
* **💾 Local SQLite Storage:** Offline-ready local database (`education_data.db`) ensuring fast access and data persistence.

---

## 🛠️ Tech Stack

* **Language:** Python 3.x
* **GUI Framework:** Tkinter / CustomTkinter
* **Database:** SQLite3 (`education_data.db`)
* **AI & Voice:** LLM API Integration, Speech-to-Text & Text-to-Speech (TTS)

---

## 🚀 Getting Started

### 1. Clone the Repository
```bash
git clone https://github.com
cd AI-Education-Desk-AURA
```

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```

### 3. Run the Application
```bash
python main.py
```

---

## 📂 Project Structure

```text
AI-Education-Desk-AURA/
│
├── main.py                # Main application entry point & dashboard UI
├── education_data.db      # Local SQLite database (auto-generated on first run)
├── requirements.txt       # Python dependencies
└── README.md              # Project documentation
```

---

## 📸 Screenshots

*(Tip: Rotate your screenshot upright and upload it to an `assets/` folder, then link it here!)*
```markdown
![AI Education Desk Dashboard](assets/dashboard.png)
```

---

## 📄 License

This project is open-source and available under the [MIT License](LICENSE).
