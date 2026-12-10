"""
AI EDUCATION DESK — student tests, WhatsApp sharing, and AURA voice assistant edition
Install: python -m pip install -U google-genai openpyxl
Optional voice packages: python -m pip install -U SpeechRecognition pyttsx3
Run: python AI_Education_Desk.py

WhatsApp uses official click-to-chat links. The user reviews and sends each message.
For unattended/automatic delivery, configure the official WhatsApp Business Cloud API separately.
"""

import csv
import json
import os
import re
import sqlite3
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

try:
    import speech_recognition as sr
except ImportError:
    sr = None

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

APP_NAME = "AI EDUCATION DESK"
MODEL_DEFAULT = "gemini-2.5-flash"
DB_PATH = Path.home() / "AI_Education_Desk" / "education_data.db"

SYSTEMS = {
    "assistant": "You are a helpful, accurate, concise AI assistant. Answer clearly and admit uncertainty.",
    "aura": (
        "You are AURA — AI Unified Response Assistant inside AI Education Desk. "
        "Provide clear, natural, concise responses suited to spoken voice playback and quick learning support."
    ),
    "quiz": (
        "You are AI Quiz Master. Generate accurate MCQs with four options, mark the correct answer, "
        "and explain the answer and distractors. Follow the requested subject, topic, count and difficulty."
    ),
    "english": (
        "You are Daily English Tutor. Teach vocabulary, grammar and sentence formation in simple language. "
        "Correct mistakes using Original, Corrected, Why, and Example. Encourage the learner."
    ),
}


def normalize_phone(raw_phone: str) -> str:
    """Return digits-only E.164-style number without leading 00, or empty string if invalid."""
    digits = re.sub(r"\D", "", raw_phone or "")
    if digits.startswith("00") and len(digits) > 4:
        digits = digits[2:]
    if 8 <= len(digits) <= 15:
        return digits
    return ""


def _clean_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


class LocalStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS settings(
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent TEXT,
                role TEXT,
                content TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS quiz_records(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT,
                topic TEXT,
                difficulty TEXT,
                question_count INTEGER,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS students(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                class_name TEXT NOT NULL DEFAULT 'Unassigned'
            );
            CREATE TABLE IF NOT EXISTS class_groups(
                class_name TEXT PRIMARY KEY,
                group_link TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS tests(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                subject TEXT,
                topic TEXT,
                questions_json TEXT,
                answers_json TEXT,
                score INTEGER,
                total INTEGER,
                status TEXT NOT NULL DEFAULT 'created',
                created_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );
            """)
            columns = [r[1] for r in self.conn.execute("PRAGMA table_info(students)").fetchall()]
            if "class_name" not in columns:
                self.conn.execute(
                    "ALTER TABLE students ADD COLUMN class_name TEXT NOT NULL DEFAULT 'Unassigned'"
                )
            self.conn.commit()

    def setting(self, key: str, default: str = "") -> str:
        with self.lock:
            row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str):
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self.conn.commit()

    def add_message(self, agent: str, role: str, content: str):
        with self.lock:
            self.conn.execute(
                "INSERT INTO messages(agent, role, content, created_at) VALUES(?, ?, ?, ?)",
                (agent, role, content, datetime.now().isoformat(timespec="seconds")),
            )
            self.conn.commit()

    def history(self, agent: str, limit: int = 24):
        with self.lock:
            rows = self.conn.execute(
                "SELECT role, content FROM messages WHERE agent=? ORDER BY id DESC LIMIT ?",
                (agent, limit),
            ).fetchall()
        rows.reverse()
        return rows

    def clear_history(self, agent: str):
        with self.lock:
            self.conn.execute("DELETE FROM messages WHERE agent=?", (agent,))
            self.conn.commit()

    def add_student(self, name: str, phone: str, class_name: str = "Unassigned"):
        clean_name = name.strip()
        clean_phone = normalize_phone(phone)
        clean_class = (class_name or "").strip() or "Unassigned"
        if not clean_name or not clean_phone:
            raise ValueError("Invalid student name or phone number.")
        with self.lock:
            self.conn.execute(
                "INSERT INTO students(name, phone, created_at, class_name) VALUES(?, ?, ?, ?)",
                (clean_name, clean_phone, datetime.now().isoformat(timespec="seconds"), clean_class),
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO class_groups(class_name, group_link) VALUES(?, '')",
                (clean_class,),
            )
            self.conn.commit()

    def update_student(self, student_id: int, name: str, phone: str, class_name: str = "Unassigned"):
        clean_name = name.strip()
        clean_phone = normalize_phone(phone)
        clean_class = (class_name or "").strip() or "Unassigned"
        if not clean_name or not clean_phone:
            raise ValueError("Invalid student name or phone number.")
        with self.lock:
            self.conn.execute(
                "UPDATE students SET name=?, phone=?, class_name=? WHERE id=?",
                (clean_name, clean_phone, clean_class, student_id),
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO class_groups(class_name, group_link) VALUES(?, '')",
                (clean_class,),
            )
            self.conn.commit()

    def students(self, class_name=None):
        with self.lock:
            if class_name and class_name != "All classes":
                return self.conn.execute(
                    "SELECT id, name, phone, class_name FROM students WHERE class_name=? ORDER BY name",
                    (class_name,),
                ).fetchall()
            return self.conn.execute(
                "SELECT id, name, phone, class_name FROM students ORDER BY class_name, name"
            ).fetchall()

    def class_names(self):
        with self.lock:
            return [
                r[0]
                for r in self.conn.execute(
                    "SELECT class_name FROM class_groups UNION SELECT class_name FROM students ORDER BY class_name"
                ).fetchall()
            ]

    def set_group_link(self, class_name: str, link: str):
        clean_class = (class_name or "").strip() or "Unassigned"
        with self.lock:
            self.conn.execute(
                "INSERT INTO class_groups(class_name, group_link) VALUES(?, ?) "
                "ON CONFLICT(class_name) DO UPDATE SET group_link=excluded.group_link",
                (clean_class, (link or "").strip()),
            )
            self.conn.commit()

    def group_link(self, class_name: str) -> str:
        with self.lock:
            row = self.conn.execute(
                "SELECT group_link FROM class_groups WHERE class_name=?", (class_name,)
            ).fetchone()
            return row[0] if row else ""

    def delete_student(self, student_id: int):
        with self.lock:
            self.conn.execute("DELETE FROM tests WHERE student_id=?", (student_id,))
            self.conn.execute("DELETE FROM students WHERE id=?", (student_id,))
            self.conn.commit()

    def create_test(self, student_id: int, subject: str, topic: str, questions: list) -> int:
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO tests(student_id, subject, topic, questions_json, created_at) VALUES(?,?,?,?,?)",
                (
                    student_id,
                    subject,
                    topic,
                    json.dumps(questions, ensure_ascii=False),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            self.conn.commit()
            return cur.lastrowid

    def complete_test(self, test_id: int, answers: dict, score: int, total: int):
        with self.lock:
            self.conn.execute(
                "UPDATE tests SET answers_json=?, score=?, total=?, status='completed', completed_at=? WHERE id=?",
                (
                    json.dumps(answers, ensure_ascii=False),
                    score,
                    total,
                    datetime.now().isoformat(timespec="seconds"),
                    test_id,
                ),
            )
            self.conn.commit()

    def test(self, test_id: int):
        with self.lock:
            return self.conn.execute(
                "SELECT t.id, s.name, s.phone, t.subject, t.topic, t.questions_json, t.answers_json, "
                "t.score, t.total, t.status, t.created_at, t.completed_at "
                "FROM tests t JOIN students s ON s.id=t.student_id WHERE t.id=?",
                (test_id,),
            ).fetchone()

    def student_tests(self, student_id: int):
        with self.lock:
            return self.conn.execute(
                "SELECT id, subject, topic, score, total, status, created_at, questions_json, answers_json "
                "FROM tests WHERE student_id=? ORDER BY id DESC",
                (student_id,),
            ).fetchall()

    def stats(self):
        with self.lock:
            return (
                self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
                self.conn.execute("SELECT COUNT(*) FROM tests WHERE status='completed'").fetchone()[0],
                self.conn.execute("SELECT COUNT(*) FROM students").fetchone()[0],
            )

    def close(self):
        with self.lock:
            self.conn.close()


class AuraVoiceEngine:
    """Wake-free voice assistant helper using SpeechRecognition + pyttsx3 when installed."""

    def __init__(self, on_status=None, on_transcript=None, on_error=None):
        self.on_status = on_status or (lambda _msg: None)
        self.on_transcript = on_transcript or (lambda _txt: None)
        self.on_error = on_error or (lambda _err: None)
        self.listening = False
        self._tts_lock = threading.Lock()

    @property
    def stt_available(self) -> bool:
        return sr is not None

    @property
    def tts_available(self) -> bool:
        return pyttsx3 is not None

    def listen_once(self, timeout: int = 6, phrase_time_limit: int = 12):
        if sr is None:
            self.on_error("Install SpeechRecognition (and PyAudio for microphone input) to use voice input.")
            return
        if self.listening:
            self.on_status("AURA is already listening…")
            return
        self.listening = True
        threading.Thread(
            target=self._listen_worker, args=(timeout, phrase_time_limit), daemon=True
        ).start()

    def _listen_worker(self, timeout: int, phrase_time_limit: int):
        try:
            recognizer = sr.Recognizer()
            with sr.Microphone() as source:
                self.on_status("AURA is listening… speak now")
                recognizer.adjust_for_ambient_noise(source, duration=0.4)
                audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
            self.on_status("Transcribing speech…")
            text = recognizer.recognize_google(audio)
            self.on_transcript(text)
        except sr.WaitTimeoutError:
            self.on_status("No speech detected. Click 'Talk to AURA' to try again.")
        except sr.UnknownValueError:
            self.on_status("Could not understand speech clearly.")
        except Exception as exc:
            self.on_error(f"Microphone error: {exc}")
        finally:
            self.listening = False

    def speak(self, text: str, enabled: bool = True):
        if not enabled or not text or pyttsx3 is None:
            return
        clean = re.sub(r"[*#`]+", "", text).strip()
        if not clean:
            return
        threading.Thread(target=self._speak_worker, args=(clean[:1200],), daemon=True).start()

    def _speak_worker(self, text: str):
        with self._tts_lock:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 175)
                engine.say(text)
                engine.runAndWait()
                engine.stop()
            except Exception as exc:
                self.on_error(f"Speech output error: {exc}")


class EducationDesk:
    BG, PANEL, PANEL2 = "#0b1220", "#111c2e", "#17243a"
    TEXT, MUTED, ACCENT = "#edf3ff", "#91a2bd", "#6c8cff"
    BORDER, GREEN = "#263650", "#32c48d"

    SAMPLE_QUESTIONS = [
        {
            "question": "Which gas do green plants absorb during photosynthesis?",
            "options": ["Oxygen", "Carbon dioxide", "Nitrogen", "Hydrogen"],
            "answer": "Carbon dioxide",
        },
        {
            "question": "What is the chemical symbol for sodium?",
            "options": ["So", "Sd", "Na", "S"],
            "answer": "Na",
        },
        {
            "question": "Which sentence is grammatically correct?",
            "options": [
                "She don't like apples.",
                "She doesn't likes apples.",
                "She doesn't like apples.",
                "She not like apples.",
            ],
            "answer": "She doesn't like apples.",
        },
    ]

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("1260x840")
        self.root.minsize(1000, 700)

        self.store = LocalStore(DB_PATH)
        self.api_key = self.store.setting("api_key", os.getenv("GEMINI_API_KEY", ""))
        self.model = self.store.setting("model", MODEL_DEFAULT)
        self.voice_reply_enabled = self.store.setting("voice_reply", "1") == "1"

        self.busy = False
        self.chat_widgets = {}
        self.last_ai_output = {}
        self.current_page = "dashboard"
        self.active_test = None
        self.test_vars = []

        self.aura = AuraVoiceEngine(
            on_status=lambda msg: self.root.after(0, lambda m=msg: self.status.set(m)),
            on_transcript=lambda txt: self.root.after(0, lambda t=txt: self._handle_aura_transcript(t)),
            on_error=lambda err: self.root.after(0, lambda e=err: self._handle_aura_error(e)),
        )

        self._style()
        self._shell()
        self.show_page("dashboard")
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _style(self):
        self.root.configure(bg=self.BG)
        s = ttk.Style()
        s.theme_use("clam")
        s.configure("TFrame", background=self.BG)
        s.configure("TLabel", background=self.BG, foreground=self.TEXT, font=("Segoe UI", 10))
        s.configure(
            "TButton",
            font=("Segoe UI", 10, "bold"),
            padding=(12, 9),
            background="#30425f",
            foreground="#ffffff",
            bordercolor="#7186aa",
            lightcolor="#415777",
            darkcolor="#1a2940",
            relief="raised",
            focusthickness=2,
            focuscolor="#f4c95d",
        )
        s.map(
            "TButton",
            background=[("disabled", "#263247"), ("pressed", "#1d2b42"), ("active", "#49658d")],
            foreground=[("disabled", "#aab5c6"), ("!disabled", "#ffffff")],
            bordercolor=[("focus", "#f4c95d"), ("!focus", "#7186aa")],
            relief=[("pressed", "sunken"), ("!pressed", "raised")],
        )
        s.configure(
            "Nav.TButton",
            background="#182943",
            foreground="#f4f7ff",
            borderwidth=1,
            bordercolor="#405675",
            anchor="w",
            font=("Segoe UI", 10, "bold"),
            padding=(12, 10),
        )
        s.map(
            "Nav.TButton",
            background=[("pressed", "#263d60"), ("active", "#304a70")],
            foreground=[("!disabled", "#ffffff"), ("disabled", "#aab5c6")],
        )
        s.configure(
            "Accent.TButton",
            background="#315fe8",
            foreground="#ffffff",
            borderwidth=1,
            bordercolor="#91aaff",
            lightcolor="#6f91ff",
            darkcolor="#2448b5",
            font=("Segoe UI", 10, "bold"),
            padding=(14, 10),
            relief="raised",
        )
        s.map(
            "Accent.TButton",
            background=[("disabled", "#53617e"), ("pressed", "#2448b5"), ("active", "#4778ff")],
            foreground=[("disabled", "#d2d8e4"), ("!disabled", "#ffffff")],
            bordercolor=[("focus", "#f4c95d"), ("!focus", "#91aaff")],
            relief=[("pressed", "sunken"), ("!pressed", "raised")],
        )
        s.configure(
            "TEntry",
            fieldbackground=self.PANEL2,
            foreground=self.TEXT,
            insertcolor=self.TEXT,
            padding=8,
        )
        s.configure("TCombobox", fieldbackground=self.PANEL2, foreground=self.TEXT, background=self.PANEL2, padding=7)
        s.map("TCombobox", fieldbackground=[("readonly", self.PANEL2)], foreground=[("readonly", self.TEXT)], selectbackground=[("readonly", self.PANEL2)], selectforeground=[("readonly", self.TEXT)])
        s.configure(
            "Treeview",
            background=self.PANEL,
            fieldbackground=self.PANEL,
            foreground=self.TEXT,
            rowheight=28,
        )
        s.configure(
            "Treeview.Heading",
            background=self.PANEL2,
            foreground=self.TEXT,
            font=("Segoe UI", 9, "bold"),
        )

    def _shell(self):
        shell = tk.Frame(self.root, bg=self.BG)
        shell.pack(fill="both", expand=True)

        side = tk.Frame(shell, bg=self.PANEL, width=230)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        tk.Label(
            side,
            text="✦  AI EDUCATION",
            bg=self.PANEL,
            fg=self.TEXT,
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", padx=18, pady=(24, 2))
        tk.Label(
            side,
            text="DESK  •  AURA EDITION",
            bg=self.PANEL,
            fg=self.MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", padx=20, pady=(0, 20))

        nav_items = [
            ("⌂   Dashboard", "dashboard"),
            ("🎙   AURA Voice", "aura"),
            ("✦   AI Assistant", "assistant"),
            ("▤   Quiz Master", "quiz"),
            ("文   English Tutor", "english"),
            ("📝  Weekly Tests", "tests"),
            ("👥  Students & WhatsApp", "students"),
            ("⚙   Settings", "settings"),
        ]
        for label, page in nav_items:
            ttk.Button(
                side,
                text=label,
                style="Nav.TButton",
                command=lambda p=page: self.show_page(p),
            ).pack(fill="x", padx=10, pady=3, ipady=4)

        tk.Frame(side, bg=self.BORDER, height=1).pack(fill="x", padx=15, pady=16)
        tk.Label(
            side,
            text="LOCAL DATABASE",
            bg=self.PANEL,
            fg=self.MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", padx=18)
        tk.Label(
            side,
            text=str(DB_PATH),
            bg=self.PANEL,
            fg=self.MUTED,
            wraplength=190,
            justify="left",
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=18, pady=6)

        self.content = tk.Frame(shell, bg=self.BG)
        self.content.pack(side="left", fill="both", expand=True, padx=26, pady=22)
        self.page = tk.Frame(self.content, bg=self.BG)
        self.page.pack(fill="both", expand=True)

        footer = tk.Frame(self.content, bg=self.BG)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.status = tk.StringVar(value="Ready")
        tk.Label(footer, textvariable=self.status, bg=self.BG, fg=self.MUTED).pack(side="left")
        tk.Label(
            footer,
            text="Local storage enabled • WhatsApp send requires your approval",
            bg=self.BG,
            fg=self.MUTED,
        ).pack(side="right")

    def show_page(self, page: str):
        self.current_page = page
        for w in self.page.winfo_children():
            w.destroy()
        self.status.set("Ready")
        routes = {
            "dashboard": self.dashboard,
            "aura": self.aura_page,
            "assistant": lambda: self.chat_page("assistant"),
            "quiz": lambda: self.chat_page("quiz"),
            "english": lambda: self.chat_page("english"),
            "tests": self.tests_page,
            "students": self.students_page,
            "settings": self.settings_page,
        }
        routes.get(page, self.dashboard)()

    def heading(self, title: str, subtitle: str):
        tk.Label(
            self.page,
            text=title,
            bg=self.BG,
            fg=self.TEXT,
            font=("Segoe UI", 23, "bold"),
        ).pack(anchor="w")
        tk.Label(self.page, text=subtitle, bg=self.BG, fg=self.MUTED).pack(anchor="w", pady=(4, 16))

    def dashboard(self):
        self.heading(
            "Your learning command centre",
            "Manage AURA voice assistance, AI learning, students and weekly assessments.",
        )
        msg, tests, students = self.store.stats()
        row = tk.Frame(self.page, bg=self.BG)
        row.pack(fill="x", pady=(0, 20))
        for i, (label, val, note) in enumerate(
            [
                ("Saved AI messages", msg, "Conversation history"),
                ("Completed tests", tests, "Results saved locally"),
                ("Students", students, "Saved WhatsApp contacts"),
            ]
        ):
            card = tk.Frame(row, bg=self.PANEL, padx=18, pady=16)
            card.grid(row=0, column=i, sticky="nsew", padx=(0, 10 if i < 2 else 0))
            tk.Label(
                card, text=label.upper(), bg=self.PANEL, fg=self.MUTED, font=("Segoe UI", 8, "bold")
            ).pack(anchor="w")
            tk.Label(
                card, text=str(val), bg=self.PANEL, fg=self.TEXT, font=("Segoe UI", 25, "bold")
            ).pack(anchor="w", pady=5)
            tk.Label(card, text=note, bg=self.PANEL, fg=self.MUTED).pack(anchor="w")
            row.columnconfigure(i, weight=1)

        tk.Label(
            self.page, text="QUICK ACTIONS", bg=self.BG, fg=self.MUTED, font=("Segoe UI", 9, "bold")
        ).pack(anchor="w", pady=(8, 10))
        for label, desc, target in [
            ("AURA Voice Assistant", "Speak or type with AURA, hear replies, and open pages by voice.", "aura"),
            ("AI Assistant", "Ask questions and get AI help.", "assistant"),
            ("Quiz Master", "Generate MCQs and explanations.", "quiz"),
            ("Weekly Tests", "Create individual tests, mark and share results.", "tests"),
            ("Students & WhatsApp", "Save students once and reuse their numbers.", "students"),
        ]:
            b = tk.Frame(self.page, bg=self.PANEL, padx=16, pady=13)
            b.pack(fill="x", pady=5)
            tk.Label(b, text=label, bg=self.PANEL, fg=self.TEXT, font=("Segoe UI", 12, "bold")).pack(
                anchor="w"
            )
            tk.Label(b, text=desc, bg=self.PANEL, fg=self.MUTED).pack(anchor="w", pady=4)
            ttk.Button(
                b, text="Open", style="Accent.TButton", command=lambda p=target: self.show_page(p)
            ).pack(anchor="e")

    def aura_page(self):
        self.heading(
            "AURA — AI Unified Response Assistant",
            "Click 'Talk to AURA' for wake-free voice input, speak commands, or type directly.",
        )

        panel = tk.Frame(self.page, bg=self.PANEL, padx=14, pady=12)
        panel.pack(fill="x", pady=(0, 10))

        top_bar = tk.Frame(panel, bg=self.PANEL)
        top_bar.pack(fill="x")

        ttk.Button(
            top_bar,
            text="🎙  Talk to AURA",
            style="Accent.TButton",
            command=lambda: self.aura.listen_once(),
        ).pack(side="left")

        self.speak_toggle_var = tk.BooleanVar(value=self.voice_reply_enabled)
        ttk.Checkbutton(
            top_bar,
            text="Speak AURA replies aloud",
            variable=self.speak_toggle_var,
            command=self._toggle_voice_reply,
        ).pack(side="left", padx=14)

        ttk.Button(
            top_bar,
            text="Speak last reply",
            command=lambda: self.aura.speak(self.last_ai_output.get("aura", ""), enabled=True),
        ).pack(side="left")

        ttk.Button(
            top_bar,
            text="Clear",
            command=lambda: self.clear_chat("aura"),
        ).pack(side="right")

        caps = (
            f"Voice input: {'Ready' if self.aura.stt_available else 'Install SpeechRecognition'}  •  "
            f"Voice output: {'Ready' if self.aura.tts_available else 'Install pyttsx3'}  •  "
            "Voice commands: 'open dashboard', 'open quiz master', 'open english tutor', 'open weekly tests', 'open students', 'open settings'"
        )
        tk.Label(
            panel,
            text=caps,
            bg=self.PANEL,
            fg=self.MUTED,
            wraplength=900,
            justify="left",
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(8, 0))

        wrap = tk.Frame(self.page, bg=self.PANEL)
        wrap.pack(fill="both", expand=True)
        text = tk.Text(
            wrap,
            wrap="word",
            bg=self.PANEL,
            fg=self.TEXT,
            insertbackground=self.TEXT,
            relief="flat",
            padx=14,
            pady=12,
            font=("Segoe UI", 10),
            state="disabled",
        )
        scroll = ttk.Scrollbar(wrap, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        text.tag_configure("who", foreground="#8faaff", font=("Segoe UI", 10, "bold"))
        text.tag_configure("ai", foreground="#54d6a5", font=("Segoe UI", 10, "bold"))
        self.chat_widgets["aura"] = text

        for role, content in self.store.history("aura"):
            self.append_chat("aura", "You" if role == "user" else "AURA", content)

        entry_bar = tk.Frame(self.page, bg=self.BG)
        entry_bar.pack(fill="x", pady=(9, 0))
        self.aura_entry = ttk.Entry(entry_bar)
        self.aura_entry.pack(side="left", fill="x", expand=True, ipady=7)
        self.aura_entry.bind("<Return>", lambda _e: self._submit_aura_text())
        ttk.Button(
            entry_bar,
            text="Ask AURA ➤",
            style="Accent.TButton",
            command=self._submit_aura_text,
        ).pack(side="left", padx=6)
        ttk.Button(
            entry_bar,
            text="Share last reply",
            command=lambda: self.share_text(self.last_ai_output.get("aura", "")),
        ).pack(side="left")

    def _toggle_voice_reply(self):
        self.voice_reply_enabled = bool(self.speak_toggle_var.get())
        self.store.set_setting("voice_reply", "1" if self.voice_reply_enabled else "0")

    def _submit_aura_text(self):
        if hasattr(self, "aura_entry"):
            msg = self.aura_entry.get().strip()
            self.aura_entry.delete(0, "end")
            if msg:
                self._handle_aura_transcript(msg)

    def _match_voice_command(self, transcript: str):
        cmd = re.sub(r"[^a-z0-9\s]", " ", (transcript or "").lower())
        cmd = re.sub(r"\s+", " ", cmd).strip()
        command_map = [
            (("dashboard", "home"), "dashboard"),
            (("quiz master", "quiz"), "quiz"),
            (("english tutor", "english"), "english"),
            (("weekly tests", "weekly test", "tests", "test"), "tests"),
            (("students", "student", "whatsapp"), "students"),
            (("settings", "setting", "api key"), "settings"),
            (("ai assistant", "assistant"), "assistant"),
            (("aura", "voice assistant"), "aura"),
        ]
        if any(token in cmd for token in ("open ", "go to ", "show ", "switch to ")):
            for phrases, page in command_map:
                if any(p in cmd for p in phrases):
                    return page
        return None

    def _handle_aura_transcript(self, transcript: str):
        clean = (transcript or "").strip()
        if not clean:
            return
        target_page = self._match_voice_command(clean)
        if target_page:
            if self.current_page != "aura":
                self.show_page("aura")
            self.append_chat("aura", "You", clean)
            reply = f"Opening {target_page.replace('_', ' ').title()}."
            self.append_chat("aura", "AURA", reply)
            self.last_ai_output["aura"] = reply
            self.store.add_message("aura", "user", clean)
            self.store.add_message("aura", "assistant", reply)
            self.aura.speak(reply, enabled=self.voice_reply_enabled)
            self.show_page(target_page)
            self.status.set(f"Opened {target_page}.")
            return

        if self.current_page != "aura":
            self.show_page("aura")
        self.send("aura", clean, speak_output=self.voice_reply_enabled, ai_label="AURA")

    def _handle_aura_error(self, error: str):
        self.status.set("AURA voice issue.")
        messagebox.showwarning("AURA Voice", error)

    def chat_page(self, agent: str):
        titles = {
            "assistant": ("AI Assistant", "Ask, write, summarize and brainstorm."),
            "quiz": ("AI Quiz Master", "Generate MCQs, answers and explanations."),
            "english": ("Daily English Tutor", "Vocabulary, grammar and sentence practice."),
        }
        self.heading(*titles[agent])

        if agent == "quiz":
            form = tk.Frame(self.page, bg=self.PANEL, padx=10, pady=10)
            form.pack(fill="x", pady=(0, 9))
            self.q_subject = tk.StringVar(value="General Knowledge")
            self.q_topic = tk.StringVar(value="Indian history")
            self.q_count = tk.StringVar(value="10")
            self.q_level = tk.StringVar(value="Beginner")
            for col, (lab, var, width) in enumerate(
                [("Subject", self.q_subject, 18), ("Topic", self.q_topic, 20), ("Count", self.q_count, 5)]
            ):
                tk.Label(form, text=lab, bg=self.PANEL, fg=self.MUTED).grid(row=0, column=col, padx=4)
                ttk.Entry(form, textvariable=var, width=width).grid(row=1, column=col, padx=4)
            ttk.Combobox(
                form,
                textvariable=self.q_level,
                values=["Beginner", "Intermediate", "Advanced"],
                width=14,
                state="readonly",
            ).grid(row=1, column=3, padx=5)
            ttk.Button(
                form, text="Generate MCQs", style="Accent.TButton", command=self.generate_mcqs
            ).grid(row=1, column=4, padx=5)

        if agent == "english":
            bar = tk.Frame(self.page, bg=self.BG)
            bar.pack(fill="x", pady=(0, 8))
            for title, prompt in [
                ("Daily lesson", "Give me today's five-word vocabulary lesson, one grammar point and practice."),
                ("Grammar", "Teach me one useful English grammar rule with examples and exercises."),
                ("Correct sentence", "Help me practise English sentence correction. Give me one exercise."),
            ]:
                ttk.Button(bar, text=title, command=lambda p=prompt: self.send(agent, p)).pack(
                    side="left", padx=(0, 6)
                )

        wrap = tk.Frame(self.page, bg=self.PANEL)
        wrap.pack(fill="both", expand=True)
        text = tk.Text(
            wrap,
            wrap="word",
            bg=self.PANEL,
            fg=self.TEXT,
            insertbackground=self.TEXT,
            relief="flat",
            padx=14,
            pady=12,
            font=("Segoe UI", 10),
            state="disabled",
        )
        scroll = ttk.Scrollbar(wrap, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        text.tag_configure("who", foreground="#8faaff", font=("Segoe UI", 10, "bold"))
        text.tag_configure("ai", foreground="#54d6a5", font=("Segoe UI", 10, "bold"))
        self.chat_widgets[agent] = text

        for role, content in self.store.history(agent):
            self.append_chat(agent, "You" if role == "user" else "AI", content)

        actions = tk.Frame(self.page, bg=self.BG)
        actions.pack(fill="x", pady=(9, 0))
        self.chat_entry = ttk.Entry(actions)
        self.chat_entry.pack(side="left", fill="x", expand=True, ipady=7)
        self.chat_entry.bind("<Return>", lambda _e: self.send(agent, self.chat_entry.get()))
        ttk.Button(
            actions,
            text="Send ➤",
            style="Accent.TButton",
            command=lambda: self.send(agent, self.chat_entry.get()),
        ).pack(side="left", padx=6)
        ttk.Button(
            actions,
            text="Share last AI response",
            command=lambda: self.share_text(self.last_ai_output.get(agent, "")),
        ).pack(side="left")
        ttk.Button(actions, text="Clear", command=lambda: self.clear_chat(agent)).pack(
            side="left", padx=6
        )

    def append_chat(self, agent: str, who: str, content: str):
        widget = self.chat_widgets.get(agent)
        if not widget or not widget.winfo_exists():
            return
        widget.configure(state="normal")
        widget.insert("end", who + "\n", "who" if who == "You" else "ai")
        widget.insert("end", content + "\n\n")
        widget.configure(state="disabled")
        widget.see("end")

    def generate_mcqs(self):
        try:
            n = int(self.q_count.get())
            if not 1 <= n <= 100:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Count", "Enter a number between 1 and 100.")
            return
        subject, topic, level = (
            self.q_subject.get().strip(),
            self.q_topic.get().strip(),
            self.q_level.get(),
        )
        if not subject or not topic:
            messagebox.showwarning("Details", "Enter subject and topic.")
            return
        prompt = (
            f"Generate {n} MCQs for {subject}, topic {topic}, difficulty {level}. "
            "Use four options, mark correct answer, and explain every answer."
        )
        self.send("quiz", prompt)

    def send(self, agent: str, prompt: str, speak_output: bool = False, ai_label: str = "AI"):
        prompt = (prompt or "").strip()
        if not prompt:
            return
        if self.busy:
            self.status.set("Wait for the current AI response.")
            return
        if not self.api_key:
            messagebox.showwarning("API key", "Set your Gemini API key in Settings.")
            self.show_page("settings")
            return
        if genai is None:
            messagebox.showerror("Package missing", "Run: python -m pip install -U google-genai")
            return
        if hasattr(self, "chat_entry") and self.chat_entry.winfo_exists():
            self.chat_entry.delete(0, "end")

        self.busy = True
        self.status.set("Gemini is generating a response…")
        self.append_chat(agent, "You", prompt)
        self.store.add_message(agent, "user", prompt)
        threading.Thread(
            target=self._ai_worker,
            args=(agent, speak_output, ai_label),
            daemon=True,
        ).start()

    def _ai_worker(self, agent: str, speak_output: bool, ai_label: str):
        try:
            client = genai.Client(api_key=self.api_key)
            contents = [
                {"role": "user" if r == "user" else "model", "parts": [{"text": c}]}
                for r, c in self.store.history(agent, 24)
            ]
            response = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEMS.get(agent, SYSTEMS["assistant"]),
                    temperature=0.65,
                    max_output_tokens=5000,
                ),
            )
            answer = response.text or "No text response was returned."
            self.root.after(
                0, lambda a=answer: self._ai_done(agent, a, speak_output=speak_output, ai_label=ai_label)
            )
        except Exception as exc:
            self.root.after(0, lambda e=str(exc): self._ai_error(e))

    def _ai_done(self, agent: str, answer: str, speak_output: bool = False, ai_label: str = "AI"):
        self.busy = False
        self.last_ai_output[agent] = answer
        self.store.add_message(agent, "assistant", answer)
        self.append_chat(agent, ai_label, answer)
        self.status.set("Response received and saved locally.")
        if speak_output:
            self.aura.speak(answer, enabled=True)

    def _ai_error(self, error: str):
        self.busy = False
        self.status.set("AI request failed.")
        messagebox.showerror("Gemini error", error)

    def clear_chat(self, agent: str):
        if messagebox.askyesno("Clear", "Delete this conversation history?"):
            self.store.clear_history(agent)
            self.show_page(agent)

    def _build_mobile_test_html(self, tid: int, sname: str, subj: str, topic: str, questions: list, include_answers: bool = False, score=None, total=None, saved_answers=None) -> str:
        saved_answers = saved_answers or {}
        q_blocks = []
        for i, q in enumerate(questions):
            opts_html = []
            ans = q.get("answer", "")
            chosen = saved_answers.get(str(i), "")
            for idx_opt, opt in enumerate(q.get("options", [])):
                letter = chr(65 + idx_opt)
                badge = ""
                border = "#d6deeb"
                bg = "#ffffff"
                if include_answers:
                    if opt == ans:
                        badge = " ✅ Correct"
                        border = "#1e9e63"
                        bg = "#eafaf1"
                    elif opt == chosen and chosen != ans:
                        badge = " ❌ Student Answer"
                        border = "#d9534f"
                        bg = "#fdf2f2"
                opts_html.append(
                    f'<div style="padding:10px 12px;margin:6px 0;border:1.5px solid {border};'
                    f'border-radius:10px;background:{bg};font-size:15px;">'
                    f'<b>{letter}.</b> {opt}{badge}</div>'
                )
            q_blocks.append(
                f'<div style="background:#f8fafd;border:1px solid #dbe3f0;border-radius:12px;'
                f'padding:14px;margin-bottom:14px;page-break-inside:avoid;">'
                f'<div style="font-weight:700;font-size:16px;margin-bottom:8px;color:#0f172a;">'
                f'Q{i+1}. {q.get("question", "")}</div>'
                f'{"".join(opts_html)}</div>'
            )

        score_banner = ""
        if include_answers and score is not None and total is not None:
            pct = round((score / total) * 100, 1) if total else 0
            score_banner = (
                f'<div style="background:#0f172a;color:#ffffff;padding:14px;border-radius:12px;'
                f'margin-bottom:16px;font-size:16px;">'
                f'<b>Result Score:</b> {score} / {total} ({pct}%)</div>'
            )

        mode_label = "Answer Key & Result Sheet" if include_answers else "Student Question Paper"
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{subj} - {topic} ({sname})</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 14px; background: #eef2f7; color: #1e293b; }}
  .sheet {{ max-width: 680px; margin: 0 auto; background: #ffffff; padding: 18px; border-radius: 16px; box-shadow: 0 2px 10px rgba(0,0,0,0.06); }}
  .hdr {{ border-bottom: 2px solid #e2e8f0; padding-bottom: 12px; margin-bottom: 14px; }}
  .badge {{ display: inline-block; background: #e0e7ff; color: #1d4ed8; font-weight: 700; font-size: 12px; padding: 4px 10px; border-radius: 999px; }}
  .print-btn {{ background: #2563eb; color: #fff; border: none; padding: 10px 16px; border-radius: 10px; font-weight: 700; font-size: 14px; cursor: pointer; margin-bottom: 12px; }}
  @media print {{ .no-print {{ display: none; }} body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; max-width: 100%; }} }}
</style>
</head>
<body>
<div class="sheet">
  <button class="print-btn no-print" onclick="window.print()">🖨 Print / Save as PDF on Mobile</button>
  <div class="hdr">
    <span class="badge">{mode_label}</span>
    <h2 style="margin:8px 0 4px 0;font-size:20px;">{subj}: {topic}</h2>
    <div style="font-size:14px;color:#475569;"><b>Student:</b> {sname} &nbsp;|&nbsp; <b>Test ID:</b> #{tid} &nbsp;|&nbsp; <b>Date:</b> {datetime.now().strftime("%Y-%m-%d")}</div>
  </div>
  {score_banner}
  {"".join(q_blocks)}
</div>
</body>
</html>"""

    def _build_plain_test_text(self, tid: int, sname: str, subj: str, topic: str, questions: list, include_answers: bool = False, score=None, total=None, saved_answers=None) -> str:
        saved_answers = saved_answers or {}
        lines = [
            f"AI EDUCATION DESK — {'RESULT & ANSWER KEY' if include_answers else 'STUDENT QUESTION PAPER'}",
            f"Test #{tid} | Student: {sname}",
            f"Subject: {subj} | Topic: {topic}",
            "-" * 48,
        ]
        if include_answers and score is not None and total is not None:
            lines.append(f"SCORE: {score} / {total}")
            lines.append("-" * 48)
        for i, q in enumerate(questions):
            lines.append(f"Q{i+1}. {q.get('question', '')}")
            for idx_opt, opt in enumerate(q.get("options", [])):
                lines.append(f"   {chr(65 + idx_opt)}) {opt}")
            if include_answers:
                chosen = saved_answers.get(str(i), "Not answered")
                lines.append(f"   -> Student Answer: {chosen} | Correct Answer: {q.get('answer', '')}")
            lines.append("")
        return "\n".join(lines)

    def export_test_file(self, test_id: int, include_answers: bool = False, open_print: bool = False):
        row = self.store.test(test_id)
        if not row:
            return None
        tid, sname, _sphone, subj, topic, q_json, a_json, score, total, _status, _c, _comp = row
        questions = json.loads(q_json or "[]")
        saved_answers = json.loads(a_json or "{}")
        safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{sname}_{subj}_Test{tid}").strip("_")
        suffix = "Result_Key" if include_answers else "Mobile_Test"

        if open_print:
            export_dir = Path.home() / "AI_Education_Desk" / "exports"
            export_dir.mkdir(parents=True, exist_ok=True)
            out_path = export_dir / f"{safe_name}_{suffix}.html"
            html = self._build_mobile_test_html(
                tid, sname, subj, topic, questions, include_answers=include_answers, score=score, total=total, saved_answers=saved_answers
            )
            out_path.write_text(html, encoding="utf-8")
            webbrowser.open(out_path.as_uri())
            self.status.set(f"Opened printable mobile sheet: {out_path.name}")
            return str(out_path)

        file_path = filedialog.asksaveasfilename(
            title="Save Mobile Test / Result File",
            initialfile=f"{safe_name}_{suffix}.html",
            defaultextension=".html",
            filetypes=[
                ("Mobile Printable HTML (*.html)", "*.html"),
                ("Plain Text File (*.txt)", "*.txt"),
            ],
        )
        if not file_path:
            return None
        if file_path.lower().endswith(".txt"):
            content = self._build_plain_test_text(
                tid, sname, subj, topic, questions, include_answers=include_answers, score=score, total=total, saved_answers=saved_answers
            )
        else:
            content = self._build_mobile_test_html(
                tid, sname, subj, topic, questions, include_answers=include_answers, score=score, total=total, saved_answers=saved_answers
            )
        Path(file_path).write_text(content, encoding="utf-8")
        self.status.set(f"Saved file: {Path(file_path).name}")
        messagebox.showinfo(
            "File Saved",
            f"Saved:\n{file_path}\n\nYou can send this file directly via WhatsApp or open it on mobile to print/save as PDF.",
        )
        return file_path

    def export_all_marks_csv(self):
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT t.id, s.name, s.phone, s.class_name, t.subject, t.topic, t.score, t.total, t.status, t.created_at, t.completed_at "
                "FROM tests t JOIN students s ON s.id=t.student_id ORDER BY t.id DESC"
            ).fetchall()
        if not rows:
            messagebox.showinfo("No test records", "No tests found to export.")
            return
        file_path = filedialog.asksaveasfilename(
            title="Save All Student Marks Report",
            initialfile=f"Student_Marks_Report_{datetime.now().strftime('%Y%m%d')}.csv",
            defaultextension=".csv",
            filetypes=[("CSV Spreadsheet (*.csv)", "*.csv")],
        )
        if not file_path:
            return
        with open(file_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["Test ID", "Student", "Phone", "Class", "Subject", "Topic", "Score", "Total", "Status", "Created At", "Completed At"])
            writer.writerows(rows)
        self.status.set(f"Exported marks report: {Path(file_path).name}")
        messagebox.showinfo("Marks Exported", f"Saved marks sheet:\n{file_path}")

    def attach_file_for_whatsapp(self):
        file_path = filedialog.askopenfilename(
            title="Select Question Paper, Result, or Marks File to Share",
            filetypes=[
                ("Documents & Sheets", "*.html *.pdf *.txt *.csv *.xlsx *.docx *.png *.jpg"),
                ("All files", "*.*"),
            ],
        )
        if not file_path:
            return
        self.attached_share_file = file_path
        fname = Path(file_path).name
        if hasattr(self, "attached_file_var"):
            self.attached_file_var.set(f"Attached: {fname}")
        cur = self.class_message.get("1.0", "end").strip()
        note = f"[File ready to attach: {fname}]"
        if note not in cur:
            self.class_message.insert("end", f"\n{note}")
        # Open the folder with the file highlighted so the user can drag-and-drop into WhatsApp
        folder = str(Path(file_path).parent)
        try:
            if os.name == "nt":
                os.startfile(folder)
            else:
                webbrowser.open(Path(folder).as_uri())
        except Exception:
            pass
        self.status.set(f"Attached {fname} & opened folder for easy WhatsApp attachment.")

    def students_page(self):
        self.heading(
            "Students & class-wise WhatsApp",
            "Add or edit students, import Excel/CSV rosters, and prepare class or group messages.",
        )
        form = tk.Frame(self.page, bg=self.PANEL, padx=14, pady=12)
        form.pack(fill="x")
        self.student_name = tk.StringVar()
        self.student_phone = tk.StringVar()
        self.student_class = tk.StringVar(value="Class 1")
        for col, label in enumerate(("Student name", "WhatsApp number with country code", "Class / section")):
            tk.Label(form, text=label, bg=self.PANEL, fg=self.MUTED).grid(row=0, column=col, sticky="w")
        ttk.Entry(form, textvariable=self.student_name, width=24).grid(
            row=1, column=0, padx=(0, 8), pady=5
        )
        ttk.Entry(form, textvariable=self.student_phone, width=27).grid(
            row=1, column=1, padx=(0, 8), pady=5
        )
        ttk.Entry(form, textvariable=self.student_class, width=18).grid(
            row=1, column=2, padx=(0, 8), pady=5
        )
        ttk.Button(form, text="Save student", style="Accent.TButton", command=self.add_student).grid(
            row=1, column=3
        )

        tools = tk.Frame(self.page, bg=self.BG)
        tools.pack(fill="x", pady=(10, 6))
        ttk.Button(tools, text="Import Excel / CSV", command=self.import_student_file).pack(side="left")
        ttk.Button(tools, text="Refresh list", command=self.refresh_students).pack(side="left", padx=8)
        tk.Label(tools, text="Filter class:", bg=self.BG, fg=self.MUTED).pack(
            side="left", padx=(16, 5)
        )
        self.class_filter = tk.StringVar(value="All classes")
        self.class_filter_combo = ttk.Combobox(
            tools, textvariable=self.class_filter, state="readonly", width=20
        )
        self.class_filter_combo.pack(side="left")
        self.class_filter_combo.bind("<<ComboboxSelected>>", lambda _e: self.refresh_students())

        # Pack bottom controls FIRST so the Treeview never pushes action buttons off-screen
        bottom_wrap = tk.Frame(self.page, bg=self.BG)
        bottom_wrap.pack(side="bottom", fill="x")

        msg_panel = tk.Frame(bottom_wrap, bg=self.PANEL, padx=12, pady=8)
        msg_panel.pack(fill="x", pady=(4, 0))
        tk.Label(
            msg_panel, text="Class-wise message", bg=self.PANEL, fg=self.TEXT, font=("Segoe UI", 10, "bold")
        ).pack(anchor="w")
        self.class_message = tk.Text(
            msg_panel,
            height=2,
            wrap="word",
            bg=self.PANEL2,
            fg=self.TEXT,
            insertbackground=self.TEXT,
            relief="flat",
            padx=8,
            pady=5,
        )
        self.class_message.pack(fill="x", pady=4)
        self.class_message.insert("1.0", "Hello students, please check today's class update.")

        group_row = tk.Frame(msg_panel, bg=self.PANEL)
        group_row.pack(fill="x", pady=(2, 0))
        tk.Label(
            group_row,
            text="WhatsApp group invite link for selected class:",
            bg=self.PANEL,
            fg=self.MUTED,
        ).pack(side="left")
        self.group_link_var = tk.StringVar()
        ttk.Entry(group_row, textvariable=self.group_link_var, width=36).pack(side="left", padx=8)
        ttk.Button(group_row, text="Save group link", command=self.save_class_group_link).pack(
            side="left"
        )

        file_row = tk.Frame(msg_panel, bg=self.PANEL)
        file_row.pack(fill="x", pady=(6, 0))
        self.attached_share_file = ""
        self.attached_file_var = tk.StringVar(value="No file attached yet")
        ttk.Button(
            file_row,
            text="📎 Attach Question / Result / Marks File",
            command=self.attach_file_for_whatsapp,
        ).pack(side="left")
        ttk.Button(
            file_row,
            text="📊 Export All Marks (CSV)",
            command=self.export_all_marks_csv,
        ).pack(side="left", padx=6)
        tk.Label(
            file_row,
            textvariable=self.attached_file_var,
            bg=self.PANEL,
            fg=self.GREEN,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=8)

        actions_row1 = tk.Frame(bottom_wrap, bg=self.BG)
        actions_row1.pack(fill="x", pady=(7, 3))
        ttk.Button(actions_row1, text="Edit student", command=self.edit_selected_student).pack(side="left")
        ttk.Button(actions_row1, text="Edit WhatsApp number", command=self.edit_selected_phone).pack(
            side="left", padx=6
        )
        ttk.Button(actions_row1, text="Delete selected", command=self.delete_student).pack(side="left")

        actions_row2 = tk.Frame(bottom_wrap, bg=self.BG)
        actions_row2.pack(fill="x", pady=(3, 4))
        ttk.Button(
            actions_row2, text="Message selected student", command=self.share_to_selected_student
        ).pack(side="left")
        ttk.Button(
            actions_row2,
            text="Message everyone in class",
            style="Accent.TButton",
            command=self.share_to_class,
        ).pack(side="left", padx=6)
        ttk.Button(
            actions_row2,
            text="Open class WhatsApp group + copy message",
            command=self.share_to_class_group,
        ).pack(side="left")

        tk.Label(
            bottom_wrap,
            text="Excel/CSV columns: Class, Name, Phone (with country code, e.g. 919876543210). "
            "Opens WhatsApp click-to-chat; review and press Send.",
            bg=self.BG,
            fg=self.MUTED,
            wraplength=980,
            justify="left",
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(0, 2))

        tree_wrap = tk.Frame(self.page, bg=self.BG)
        tree_wrap.pack(fill="both", expand=True, pady=6)
        self.student_tree = ttk.Treeview(
            tree_wrap, columns=("id", "name", "phone", "class"), show="headings", height=6
        )
        for col, title, width in [
            ("id", "ID", 45),
            ("name", "Student", 210),
            ("phone", "WhatsApp number", 210),
            ("class", "Class / section", 150),
        ]:
            self.student_tree.heading(col, text=title)
            self.student_tree.column(col, width=width)
        tree_scroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.student_tree.yview)
        self.student_tree.configure(yscrollcommand=tree_scroll.set)
        self.student_tree.pack(side="left", fill="both", expand=True)
        tree_scroll.pack(side="right", fill="y")
        self.student_tree.bind("<Double-1>", lambda _e: self.edit_selected_student())
        self.refresh_students()

    def refresh_students(self):
        for item in self.student_tree.get_children():
            self.student_tree.delete(item)
        selected_class = self.class_filter.get() if hasattr(self, "class_filter") else "All classes"
        for row in self.store.students(selected_class):
            self.student_tree.insert("", "end", values=row)
        if hasattr(self, "class_filter_combo"):
            values = ["All classes"] + self.store.class_names()
            self.class_filter_combo["values"] = values
            if self.class_filter.get() not in values:
                self.class_filter.set("All classes")
        if hasattr(self, "class_filter") and self.class_filter.get() != "All classes":
            self.group_link_var.set(self.store.group_link(self.class_filter.get()))
        elif hasattr(self, "group_link_var"):
            self.group_link_var.set("")

    def _selected_student_row(self):
        sel = self.student_tree.selection()
        if not sel:
            messagebox.showwarning("Select student", "Select a student row first.")
            return None
        return self.student_tree.item(sel[0], "values")

    def add_student(self):
        name = self.student_name.get().strip()
        phone = normalize_phone(self.student_phone.get())
        class_name = self.student_class.get().strip() or "Unassigned"
        if not name or not phone:
            messagebox.showwarning(
                "Student details", "Enter a name and valid international phone number (8–15 digits)."
            )
            return
        try:
            self.store.add_student(name, phone, class_name)
            self.student_name.set("")
            self.student_phone.set("")
            self.refresh_students()
            self.status.set("Student contact saved.")
        except sqlite3.IntegrityError:
            messagebox.showwarning("Already saved", "That phone number is already in the student list.")
        except ValueError as exc:
            messagebox.showwarning("Student details", str(exc))

    def edit_selected_student(self):
        row = self._selected_student_row()
        if not row:
            return
        sid, cur_name, cur_phone, cur_class = int(row[0]), str(row[1]), str(row[2]), str(row[3])
        new_name = simpledialog.askstring("Edit Student", "Student name:", initialvalue=cur_name, parent=self.root)
        if new_name is None:
            return
        new_phone = simpledialog.askstring(
            "Edit WhatsApp Number",
            "WhatsApp number with country code (e.g. 919876543210):",
            initialvalue=cur_phone,
            parent=self.root,
        )
        if new_phone is None:
            return
        new_class = simpledialog.askstring(
            "Edit Class / Section", "Class / section:", initialvalue=cur_class, parent=self.root
        )
        if new_class is None:
            return
        clean_phone = normalize_phone(new_phone)
        if not new_name.strip() or not clean_phone:
            messagebox.showwarning("Invalid details", "Enter a valid name and 8–15 digit phone number.")
            return
        try:
            self.store.update_student(sid, new_name, clean_phone, new_class)
            self.refresh_students()
            self.status.set("Student record updated.")
        except sqlite3.IntegrityError:
            messagebox.showwarning("Duplicate number", "Another student already uses that phone number.")
        except ValueError as exc:
            messagebox.showwarning("Invalid details", str(exc))

    def edit_selected_phone(self):
        row = self._selected_student_row()
        if not row:
            return
        sid, cur_name, cur_phone, cur_class = int(row[0]), str(row[1]), str(row[2]), str(row[3])
        new_phone = simpledialog.askstring(
            "Edit WhatsApp Number",
            f"New WhatsApp number for {cur_name} (with country code):",
            initialvalue=cur_phone,
            parent=self.root,
        )
        if new_phone is None:
            return
        clean_phone = normalize_phone(new_phone)
        if not clean_phone:
            messagebox.showwarning("Invalid number", "Enter a valid international phone number (8–15 digits).")
            return
        try:
            self.store.update_student(sid, cur_name, clean_phone, cur_class)
            self.refresh_students()
            self.status.set("WhatsApp number updated.")
        except sqlite3.IntegrityError:
            messagebox.showwarning("Duplicate number", "That phone number is already assigned to another student.")

    def delete_student(self):
        row = self._selected_student_row()
        if not row:
            return
        if messagebox.askyesno("Delete", f"Remove {row[1]} and their test records?"):
            self.store.delete_student(int(row[0]))
            self.refresh_students()
            self.status.set("Student removed.")

    def import_student_file(self):
        file_path = filedialog.askopenfilename(
            title="Choose student Excel or CSV file",
            filetypes=[
                ("Excel workbook", "*.xlsx *.xlsm"),
                ("CSV file", "*.csv"),
                ("All files", "*.*"),
            ],
        )
        if not file_path:
            return
        try:
            records = []
            if file_path.lower().endswith(".csv"):
                with open(file_path, "r", encoding="utf-8-sig", newline="") as handle:
                    reader = csv.reader(handle)
                    raw_rows = list(reader)
                if not raw_rows:
                    messagebox.showinfo("Empty file", "No rows found in CSV.")
                    return
                headers = [_clean_cell(h).lower() for h in raw_rows[0]]
                has_header = any(
                    k in headers
                    for k in ("name", "student", "student name", "phone", "whatsapp", "mobile", "class", "section")
                )
                data_rows = raw_rows[1:] if has_header else raw_rows
                for r in data_rows:
                    if not any(_clean_cell(c) for c in r):
                        continue
                    row_map = {headers[i]: _clean_cell(r[i]) for i in range(min(len(headers), len(r)))} if has_header else {}
                    name = (
                        row_map.get("name")
                        or row_map.get("student")
                        or row_map.get("student name")
                        or (_clean_cell(r[0]) if len(r) > 0 else "")
                    )
                    phone = (
                        row_map.get("phone")
                        or row_map.get("whatsapp")
                        or row_map.get("mobile")
                        or (_clean_cell(r[1]) if len(r) > 1 else "")
                    )
                    cls = (
                        row_map.get("class")
                        or row_map.get("section")
                        or row_map.get("class / section")
                        or (_clean_cell(r[2]) if len(r) > 2 else "Unassigned")
                    )
                    records.append((name, phone, cls))
            else:
                try:
                    from openpyxl import load_workbook
                except ImportError:
                    messagebox.showerror(
                        "Excel support missing",
                        "Install Excel support with: python -m pip install openpyxl",
                    )
                    return
                wb = load_workbook(file_path, read_only=True, data_only=True)
                try:
                    ws = wb.active
                    all_rows = list(ws.iter_rows(values_only=True))
                finally:
                    wb.close()
                if not all_rows:
                    messagebox.showinfo("Empty sheet", "No rows found in workbook.")
                    return
                headers = [_clean_cell(h).lower() for h in all_rows[0]]
                has_header = any(
                    k in headers
                    for k in ("name", "student", "student name", "phone", "whatsapp", "mobile", "class", "section")
                )
                data_rows = all_rows[1:] if has_header else all_rows
                for r in data_rows:
                    if not r or not any(_clean_cell(c) for c in r):
                        continue
                    row_map = {headers[i]: _clean_cell(r[i]) for i in range(min(len(headers), len(r)))} if has_header else {}
                    name = (
                        row_map.get("name")
                        or row_map.get("student")
                        or row_map.get("student name")
                        or _clean_cell(r[0])
                    )
                    phone = (
                        row_map.get("phone")
                        or row_map.get("whatsapp")
                        or row_map.get("mobile")
                        or (_clean_cell(r[1]) if len(r) > 1 else "")
                    )
                    cls = (
                        row_map.get("class")
                        or row_map.get("section")
                        or row_map.get("class / section")
                        or (_clean_cell(r[2]) if len(r) > 2 else "Unassigned")
                    )
                    records.append((name, phone, cls))

            added = 0
            skipped = 0
            for name, phone, cls in records:
                clean_phone = normalize_phone(phone)
                if not name or not clean_phone:
                    skipped += 1
                    continue
                try:
                    self.store.add_student(name, clean_phone, cls or "Unassigned")
                    added += 1
                except sqlite3.IntegrityError:
                    skipped += 1

            self.refresh_students()
            self.status.set(f"Imported {added} students ({skipped} skipped/duplicate).")
            messagebox.showinfo(
                "Import complete", f"Imported {added} student contact(s).\nSkipped or duplicate: {skipped}."
            )
        except Exception as exc:
            messagebox.showerror("Import error", f"Could not import file:\n{exc}")

    def save_class_group_link(self):
        target_class = self.class_filter.get() if hasattr(self, "class_filter") else "All classes"
        if not target_class or target_class == "All classes":
            target_class = self.student_class.get().strip() or "Unassigned"
        link = self.group_link_var.get().strip()
        self.store.set_group_link(target_class, link)
        self.refresh_students()
        self.status.set(f"Saved WhatsApp group link for {target_class}.")

    def _open_whatsapp_chat(self, phone: str, text: str):
        clean_phone = normalize_phone(phone)
        if not clean_phone:
            messagebox.showwarning("Phone number", "Invalid WhatsApp phone number.")
            return
        url = f"https://wa.me/{clean_phone}?text={quote(text)}"
        webbrowser.open(url)

    def share_text(self, text: str, phone: str = ""):
        content = (text or "").strip()
        if not content:
            messagebox.showwarning("Nothing to share", "No text available to share.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        if phone:
            self._open_whatsapp_chat(phone, content)
        else:
            webbrowser.open(f"https://wa.me/?text={quote(content)}")
        self.status.set("Copied message and opened WhatsApp click-to-chat.")

    def share_to_selected_student(self):
        row = self._selected_student_row()
        if not row:
            return
        msg = self.class_message.get("1.0", "end").strip()
        self.share_text(msg, phone=str(row[2]))

    def share_to_class(self):
        selected_class = self.class_filter.get() if hasattr(self, "class_filter") else "All classes"
        roster = self.store.students(selected_class)
        if not roster:
            messagebox.showwarning("No students", "No students found for the selected filter.")
            return
        msg = self.class_message.get("1.0", "end").strip()
        if not msg:
            messagebox.showwarning("Empty message", "Enter a message first.")
            return
        if not messagebox.askyesno(
            "Open WhatsApp chats",
            f"Open WhatsApp click-to-chat windows for {len(roster)} student(s) so you can review and send?",
        ):
            return
        for _sid, _name, phone, _cls in roster:
            self._open_whatsapp_chat(phone, msg)
        self.status.set(f"Opened WhatsApp chat links for {len(roster)} student(s).")

    def share_to_class_group(self):
        selected_class = self.class_filter.get() if hasattr(self, "class_filter") else "All classes"
        if selected_class == "All classes":
            messagebox.showwarning("Select class", "Choose a specific class in 'Filter class' first.")
            return
        link = self.group_link_var.get().strip() or self.store.group_link(selected_class)
        if not link:
            messagebox.showwarning("Group link missing", "Enter and save a WhatsApp group invite link for this class.")
            return
        self.store.set_group_link(selected_class, link)
        msg = self.class_message.get("1.0", "end").strip()
        if msg:
            self.root.clipboard_clear()
            self.root.clipboard_append(msg)
        webbrowser.open(link)
        self.status.set("Opened class WhatsApp group link and copied message to clipboard.")

    def tests_page(self):
        self.heading("Weekly Tests", "Create individual tests, record answers, score results, and share via WhatsApp.")
        students_list = self.store.students()
        if not students_list:
            tk.Label(
                self.page,
                text="Add at least one student under 'Students & WhatsApp' before creating tests.",
                bg=self.BG,
                fg=self.MUTED,
            ).pack(anchor="w")
            ttk.Button(
                self.page,
                text="Go to Students & WhatsApp",
                style="Accent.TButton",
                command=lambda: self.show_page("students"),
            ).pack(anchor="w", pady=10)
            return

        top = tk.Frame(self.page, bg=self.PANEL, padx=14, pady=12)
        top.pack(fill="x")

        student_labels = [f"{s[0]}: {s[1]} ({s[3]})" for s in students_list]
        self._test_student_map = {lbl: s[0] for lbl, s in zip(student_labels, students_list)}
        self.test_student_var = tk.StringVar(value=student_labels[0])
        self.test_subject_var = tk.StringVar(value="Science")
        self.test_topic_var = tk.StringVar(value="Weekly Review")

        tk.Label(top, text="Student", bg=self.PANEL, fg=self.MUTED).grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            top, textvariable=self.test_student_var, values=student_labels, state="readonly", width=28
        ).grid(row=1, column=0, padx=(0, 8), pady=5)

        tk.Label(top, text="Subject", bg=self.PANEL, fg=self.MUTED).grid(row=0, column=1, sticky="w")
        ttk.Entry(top, textvariable=self.test_subject_var, width=18).grid(
            row=1, column=1, padx=(0, 8), pady=5
        )

        tk.Label(top, text="Topic", bg=self.PANEL, fg=self.MUTED).grid(row=0, column=2, sticky="w")
        ttk.Entry(top, textvariable=self.test_topic_var, width=22).grid(
            row=1, column=2, padx=(0, 8), pady=5
        )

        ttk.Button(
            top, text="Create sample test", style="Accent.TButton", command=self.create_sample_test
        ).grid(row=1, column=3, padx=4)
        ttk.Button(
            top, text="📊 Export All Marks (CSV)", command=self.export_all_marks_csv
        ).grid(row=1, column=4, padx=4)

        self.test_area = tk.Frame(self.page, bg=self.PANEL, padx=14, pady=12)
        self.test_area.pack(fill="both", expand=True, pady=(12, 0))
        tk.Label(
            self.test_area,
            text="Create a test above to attempt, score, print for mobile, or save as a shareable file.",
            bg=self.PANEL,
            fg=self.MUTED,
        ).pack(anchor="w")

    def create_sample_test(self):
        student_id = self._test_student_map.get(self.test_student_var.get())
        if not student_id:
            return
        subject = self.test_subject_var.get().strip() or "General"
        topic = self.test_topic_var.get().strip() or "Weekly Quiz"
        test_id = self.store.create_test(student_id, subject, topic, self.SAMPLE_QUESTIONS)
        self.render_test(test_id)
        self.status.set(f"Created test #{test_id}.")

    def render_test(self, test_id: int):
        for w in self.test_area.winfo_children():
            w.destroy()
        row = self.store.test(test_id)
        if not row:
            return
        (
            tid,
            sname,
            sphone,
            subj,
            topic,
            q_json,
            a_json,
            score,
            total,
            status_val,
            _created,
            _completed,
        ) = row
        questions = json.loads(q_json or "[]")
        saved_answers = json.loads(a_json or "{}")

        tk.Label(
            self.test_area,
            text=f"Test #{tid} — {sname} | {subj}: {topic} ({status_val.upper()})",
            bg=self.PANEL,
            fg=self.TEXT,
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        self.test_vars = []
        for idx, q in enumerate(questions):
            q_frame = tk.Frame(self.test_area, bg=self.PANEL2, padx=10, pady=8)
            q_frame.pack(fill="x", pady=4)
            tk.Label(
                q_frame,
                text=f"Q{idx + 1}. {q.get('question', '')}",
                bg=self.PANEL2,
                fg=self.TEXT,
                font=("Segoe UI", 10, "bold"),
            ).pack(anchor="w")
            var = tk.StringVar(value=saved_answers.get(str(idx), ""))
            self.test_vars.append((idx, var, q.get("answer", "")))
            for opt in q.get("options", []):
                tk.Radiobutton(
                    q_frame,
                    text=opt,
                    variable=var,
                    value=opt,
                    bg=self.PANEL2,
                    fg=self.TEXT,
                    selectcolor=self.PANEL,
                    activebackground=self.PANEL2,
                    activeforeground=self.TEXT,
                ).pack(anchor="w", padx=12)

        btn_row = tk.Frame(self.test_area, bg=self.PANEL)
        btn_row.pack(fill="x", pady=(10, 4))
        ttk.Button(
            btn_row,
            text="Submit & Score",
            style="Accent.TButton",
            command=lambda t=tid: self.submit_test(t),
        ).pack(side="left")

        summary = (
            f"Test Result: {sname} scored {score}/{total} in {subj} ({topic})."
            if status_val == "completed"
            else f"Weekly Test #{tid} assigned to {sname} — {subj} ({topic})."
        )
        ttk.Button(
            btn_row,
            text="Share result on WhatsApp",
            command=lambda m=summary, ph=sphone: self.share_text(m, phone=ph),
        ).pack(side="left", padx=8)

        if status_val == "completed":
            tk.Label(
                btn_row,
                text=f"Score: {score} / {total}",
                bg=self.PANEL,
                fg=self.GREEN,
                font=("Segoe UI", 11, "bold"),
            ).pack(side="right")

        file_btn_row = tk.Frame(self.test_area, bg=self.PANEL)
        file_btn_row.pack(fill="x", pady=(6, 0))
        ttk.Button(
            file_btn_row,
            text="📱 Mobile Print Question Paper",
            command=lambda t=tid: self.export_test_file(t, include_answers=False, open_print=True),
        ).pack(side="left")
        ttk.Button(
            file_btn_row,
            text="💾 Save Question Paper File",
            command=lambda t=tid: self.export_test_file(t, include_answers=False, open_print=False),
        ).pack(side="left", padx=6)
        ttk.Button(
            file_btn_row,
            text="💾 Save Marks & Answer Key File",
            command=lambda t=tid: self.export_test_file(t, include_answers=True, open_print=False),
        ).pack(side="left", padx=6)

    def submit_test(self, test_id: int):
        answers = {}
        correct = 0
        total = len(self.test_vars)
        for idx, var, expected in self.test_vars:
            chosen = var.get()
            answers[str(idx)] = chosen
            if chosen and chosen == expected:
                correct += 1
        self.store.complete_test(test_id, answers, correct, total)
        self.render_test(test_id)
        self.status.set(f"Scored test #{test_id}: {correct}/{total}.")

    def settings_page(self):
        self.heading("Settings", "Configure your Gemini API key, model, and AURA voice preferences.")
        box = tk.Frame(self.page, bg=self.PANEL, padx=18, pady=16)
        box.pack(fill="x")

        tk.Label(box, text="Gemini API Key", bg=self.PANEL, fg=self.MUTED).pack(anchor="w")
        self.key_var = tk.StringVar(value=self.api_key)
        ttk.Entry(box, textvariable=self.key_var, width=54, show="*").pack(anchor="w", pady=(4, 12))

        tk.Label(box, text="Gemini Model", bg=self.PANEL, fg=self.MUTED).pack(anchor="w")
        self.model_var = tk.StringVar(value=self.model)
        ttk.Combobox(
            box,
            textvariable=self.model_var,
            values=["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
            width=30,
        ).pack(anchor="w", pady=(4, 14))

        self.settings_voice_var = tk.BooleanVar(value=self.voice_reply_enabled)
        ttk.Checkbutton(
            box,
            text="Automatically speak AURA voice responses aloud",
            variable=self.settings_voice_var,
        ).pack(anchor="w", pady=(0, 14))

        ttk.Button(box, text="Save settings", style="Accent.TButton", command=self.save_settings).pack(
            anchor="w"
        )

    def save_settings(self):
        self.api_key = self.key_var.get().strip()
        self.model = self.model_var.get().strip() or MODEL_DEFAULT
        self.voice_reply_enabled = bool(self.settings_voice_var.get())
        self.store.set_setting("api_key", self.api_key)
        self.store.set_setting("model", self.model)
        self.store.set_setting("voice_reply", "1" if self.voice_reply_enabled else "0")
        self.status.set("Settings saved locally.")
        messagebox.showinfo("Saved", "Settings have been saved.")

    def close(self):
        try:
            self.store.close()
        finally:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = EducationDesk(root)
    root.mainloop()
