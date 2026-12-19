# HireSignal AI — End-to-End HR Recruitment Co-Pilot

An AI-powered recruiter workflow dashboard built with **Flask**, **Tailwind CSS (CDN)**, **Vanilla JS**, **`pypdf`**, and **Google Gemini (`gemini-3.5-flash-lite`)** using strict structured JSON outputs.

Instead of a basic resume classifier, **HireSignal AI** mirrors the real recruiter workflow across 3 connected tabs:

1. **Tab 1 — Job Studio:** Paste a raw JD → generate an inclusive, ready-to-publish job posting (with 1-click Copy & Raw Markdown toggle), platform recommendations with role-specific reasons, bias-check improvements, and an **editable Must-Have vs. Nice-to-Have rubric** that syncs directly into Tab 2.
2. **Tab 2 — Batch Resume Screener (Core):** Drag-and-drop multiple PDF/TXT resumes → get a ranked leaderboard with circular Match Score rings, `Top Pick` / `Strong Potential` / `Reject` badges, expandable **Reasoning Cards** (strengths, red flags, verbatim evidence snippets, rubric checklist matrix), **Blind Screening (Bias Shield) toggle**, head-to-head **Compare Modal**, search/score filters, Shortlist/Reject toggles, and **CSV Export**.
3. **Tab 3 — Interview Prep & Outreach:** Pick any shortlisted candidate → generate **3 gap-targeted interview questions** (with "What Great Looks Like" + follow-up probes) plus editable **Interview Invite** and **Warm Rejection** emails ready to copy or open in your mail client.

---

## Quick Start (Windows PowerShell)

### 1. Paste your Gemini API Key in `.env`
Open `.env` in the project root and replace `YOUR_GEMINI_API_KEY_HERE` with your key from [Google AI Studio](https://aistudio.google.com/apikey):

```env
GEMINI_API_KEY=AIzaSy...your_actual_key...
```

> **No API key handy yet?** Click **Demo Mode (Sample Resumes & JD)** in the top bar—the entire 3-tab workflow works interactively right away!

### 2. Activate the virtual environment & run
```powershell
.\.venv\Scripts\Activate.ps1
python app.py
```

Open **http://127.0.0.1:5000** in your browser.

---

## Project Structure
```text
├── app.py               # Flask backend, pypdf extractor & Gemini 3.5 Flash Lite structured outputs
├── requirements.txt     # Python dependencies
├── .env                 # Local Gemini API key (gitignored)
├── .env.example         # Template env file
├── templates/
│   └── index.html       # 3-tab recruiter dashboard UI (Tailwind CDN + Lucide icons)
├── static/
│   ├── style.css        # Score rings, micro-interactions, Markdown preview & print CSS
│   └── app.js           # Client state, drag-drop upload, rubric sync, blind mode, compare modal
└── sample_resumes/      # Ready-to-upload sample .txt resumes for testing batch upload
```
