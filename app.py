"""HireSignal AI — End-to-End AI-Powered HR Recruitment Co-Pilot.

Flask backend powered by Google Gemini (`google-genai`, `gemini-3.5-flash-lite`)
with structured JSON output, `pypdf` resume extraction, and an instant
Hackathon Demo Mode that works even before an API key is configured.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from pypdf import PdfReader

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
SAMPLE_RESUMES_DIR = BASE_DIR / "sample_resumes"

MODEL_NAME = "gemini-3.5-flash-lite"
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md"}
MAX_RESUME_CHARS = 14000
MAX_JD_CHARS = 10000
BATCH_CHUNK_SIZE = 4

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 20 MB total upload limit


# ---------------------------------------------------------------------------
# Pydantic Schemas for Gemini Structured JSON Output
# ---------------------------------------------------------------------------


class PlatformRecommendation(BaseModel):
    name: str = Field(description="Job board or sourcing platform name, e.g. LinkedIn, Wellfound, Naukri")
    tier: str = Field(description="Priority tier: 'Primary', 'High-ROI', or 'Niche'")
    category: str = Field(description="Short category label, e.g. 'Professional Network', 'Startup Board', 'Developer Community'")
    reason: str = Field(description="Specific reason why this platform fits THIS exact role, seniority, and location")
    posting_tip: str = Field(description="One actionable tip to boost qualified applicant quality on this platform")
    estimated_fit_score: int = Field(description="Integer 1-100 representing fit of this platform for the role")


class RubricItem(BaseModel):
    skill: str = Field(description="Concise skill or requirement name (2-5 words)")
    weight: int = Field(description="Relative weight points (must-haves typically 15-30, nice-to-haves 5-15)")
    description: str = Field(description="What strong evidence looks like for this criterion")


class EvaluationRubric(BaseModel):
    must_haves: list[RubricItem] = Field(description="4 to 6 critical must-have criteria")
    nice_to_haves: list[RubricItem] = Field(description="3 to 5 valuable nice-to-have criteria")


class JobStudioOutput(BaseModel):
    job_title: str = Field(description="Polished role title")
    headline: str = Field(description="Punchy 1-line employer-brand hook for the top of the posting")
    summary: str = Field(description="Engaging 2-3 sentence overview of the opportunity")
    about_role: str = Field(description="Short paragraph explaining impact and team context")
    responsibilities: list[str] = Field(description="5 to 7 crisp, outcome-focused bullet points")
    requirements: list[str] = Field(description="5 to 7 clear must-have qualifications")
    nice_to_haves: list[str] = Field(description="3 to 5 bonus qualifications")
    benefits: list[str] = Field(description="4 to 5 compelling perks/working norms tailored to the location/remote mode")
    compensation_band_hint: str = Field(description="Brief note on how to frame compensation transparently (do not invent fake salaries if none given)")
    polished_posting_markdown: str = Field(description="Complete, ready-to-publish job posting in clean Markdown")
    bias_check_notes: list[str] = Field(description="2 to 3 inclusive-language or clarity improvements made relative to the raw JD")
    platforms: list[PlatformRecommendation] = Field(description="4 to 5 recommended platforms tailored to this role")
    rubric: EvaluationRubric = Field(description="Structured Must-Have vs Nice-to-Have rubric to evaluate resumes in Tab 2")


class RubricCheck(BaseModel):
    criterion: str = Field(description="Criterion name matching the evaluation rubric")
    type: str = Field(description="'must_have' or 'nice_to_have'")
    met: str = Field(description="'Met', 'Partial', or 'Missing'")
    note: str = Field(description="Brief 1-sentence justification")


class EvidenceSnippet(BaseModel):
    label: str = Field(description="Short tag like 'Production Impact', 'Core Stack', or 'Gap Signal'")
    quote: str = Field(description="Short verbatim snippet or close paraphrase directly from the resume (max 28 words)")
    relevance: str = Field(description="Why this matters for the hiring decision")


class ScoreBreakdown(BaseModel):
    must_have_score: int = Field(description="0-100 score on must-have rubric criteria")
    nice_to_have_score: int = Field(description="0-100 score on nice-to-have criteria")
    experience_score: int = Field(description="0-100 score on seniority and domain relevance")
    impact_score: int = Field(description="0-100 score on measurable outcomes and ownership")


class CandidateEvaluation(BaseModel):
    source_id: str = Field(description="Exact source_id string provided in the input prompt")
    candidate_name: str = Field(description="Candidate full name extracted from resume")
    email: str = Field(description="Email address extracted from resume, or empty string if missing")
    current_title: str = Field(description="Most recent role or headline")
    years_experience: str = Field(description="Estimated total relevant experience, e.g. '4.5 yrs'")
    location: str = Field(description="City/Country or 'Remote' if mentioned, else 'Not specified'")
    match_score: int = Field(description="Overall weighted fit score from 0 to 100")
    status: str = Field(description="Strictly one of: 'Top Pick', 'Strong Potential', 'Reject'")
    executive_summary: str = Field(description="Crisp 2-sentence recruiter summary explaining the verdict")
    standout_signal: str = Field(description="Single strongest differentiator or reason to talk (or pass)")
    recommended_next_step: str = Field(description="Concrete action like 'Fast-track to hiring manager screen' or 'Send warm rejection'")
    score_breakdown: ScoreBreakdown
    skills_matched: list[str] = Field(description="Key skills matched from the JD/rubric (4-10 items)")
    skills_missing: list[str] = Field(description="Important JD skills missing or weak (1-6 items)")
    rubric_checks: list[RubricCheck] = Field(description="One entry per rubric criterion provided")
    strengths: list[str] = Field(description="3 concise, evidence-backed strengths")
    red_flags: list[str] = Field(description="1 to 3 honest red flags, gaps, or risks to verify")
    evidence_snippets: list[EvidenceSnippet] = Field(description="2 to 4 direct evidence excerpts from the resume")


class BatchScreeningResponse(BaseModel):
    candidates: list[CandidateEvaluation]
    cohort_insight: str = Field(description="2-sentence recruiter insight summarizing the quality and patterns across this batch")


class InterviewQuestion(BaseModel):
    category: str = Field(description="One of: 'Technical Deep Dive', 'System Design', 'Gap Probe', 'Behavioral'")
    difficulty: str = Field(description="One of: 'Core', 'High Signal', 'Stretch'")
    target_gap: str = Field(description="Specific resume gap or claim this question validates")
    question: str = Field(description="Tailored interview question referencing the candidate's actual background")
    what_good_looks_like: str = Field(description="Key signals of a strong answer")
    follow_up_probe: str = Field(description="Smart follow-up question to go deeper")


class InterviewPrepOutput(BaseModel):
    interviewer_focus_note: str = Field(description="1-2 sentence briefing note for the interviewer before the call")
    questions: list[InterviewQuestion] = Field(description="Exactly 3 sharp, tailored questions targeting the candidate's specific gaps")
    invite_email_subject: str = Field(description="Compelling, concise subject line for the interview invite email")
    invite_email_body: str = Field(description="Warm, personalized ready-to-send interview invite email referencing specific resume highlights")
    warm_rejection_subject: str = Field(description="Respectful subject line for a warm rejection / talent pool email")
    warm_rejection_body: str = Field(description="Constructive, human warm rejection email for optional future nurturing")


# ---------------------------------------------------------------------------
# Gemini Client Helpers
# ---------------------------------------------------------------------------


def get_api_key() -> str | None:
    """Return configured Gemini API key if it looks real (not placeholder)."""
    key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not key or key.upper().startswith("YOUR_") or "REPLACE" in key.upper():
        return None
    return key


def get_genai_client() -> genai.Client:
    api_key = get_api_key()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not configured. Paste your key into .env or switch on Demo Mode."
        )
    return genai.Client(api_key=api_key)


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def call_gemini_structured(prompt: str, schema: type[BaseModel], system_instruction: str) -> dict[str, Any]:
    """Call Gemini 3.5 Flash Lite expecting a strict Pydantic JSON schema response."""
    client = get_genai_client()
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.25,
        ),
    )

    parsed = getattr(response, "parsed", None)
    if parsed is not None:
        if isinstance(parsed, BaseModel):
            return parsed.model_dump()
        if isinstance(parsed, dict):
            return parsed

    raw_text = response.text or ""
    data = json.loads(_strip_json_fences(raw_text))
    validated = schema.model_validate(data)
    return validated.model_dump()


# ---------------------------------------------------------------------------
# File Extraction & Normalization Helpers
# ---------------------------------------------------------------------------


def extract_text_from_upload(file_storage) -> tuple[str, str]:
    """Extract clean plain text from an uploaded PDF, TXT, or MD file."""
    filename = Path(file_storage.filename or "resume.txt").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '{ext}' for {filename}. Upload PDF, TXT, or MD.")

    raw_bytes = file_storage.read()
    if not raw_bytes:
        raise ValueError(f"File '{filename}' is empty.")

    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        for page in reader.pages:
            txt = page.extract_text() or ""
            if txt.strip():
                pages.append(txt.strip())
        extracted = "\n\n".join(pages)
        if not extracted.strip():
            raise ValueError(
                f"Could not extract selectable text from '{filename}'. It may be a scanned image PDF."
            )
    else:
        for encoding in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                extracted = raw_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            extracted = raw_bytes.decode("utf-8", errors="ignore")

    extracted = re.sub(r"[ \t]+", " ", extracted)
    extracted = re.sub(r"\n{3,}", "\n\n", extracted).strip()
    return filename, extracted[:MAX_RESUME_CHARS]


def normalize_status(status: str, score: int) -> str:
    s = (status or "").strip().lower()
    if "top" in s:
        return "Top Pick"
    if "strong" in s or "potential" in s or "maybe" in s:
        return "Strong Potential"
    if "reject" in s or "pass" in s or "no" in s:
        return "Reject"
    if score >= 80:
        return "Top Pick"
    if score >= 60:
        return "Strong Potential"
    return "Reject"


def sanitize_csv_cell(value: Any) -> str:
    """Prevent spreadsheet formula injection when exporting CSV files."""
    text = str(value if value is not None else "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def compute_batch_metrics(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(candidates)
    if total == 0:
        return {
            "total": 0,
            "top_picks": 0,
            "strong_potential": 0,
            "rejected": 0,
            "avg_score": 0,
            "est_minutes_saved": 0,
        }
    top_picks = sum(1 for c in candidates if c.get("status") == "Top Pick")
    strong = sum(1 for c in candidates if c.get("status") == "Strong Potential")
    rejected = sum(1 for c in candidates if c.get("status") == "Reject")
    avg_score = round(sum(int(c.get("match_score", 0)) for c in candidates) / total)
    # Benchmark assumption: ~6 min manual first-pass screening vs seconds with AI co-pilot
    est_minutes_saved = max(6, total * 6)
    return {
        "total": total,
        "top_picks": top_picks,
        "strong_potential": strong,
        "rejected": rejected,
        "avg_score": avg_score,
        "est_minutes_saved": est_minutes_saved,
    }


# ---------------------------------------------------------------------------
# Hackathon Demo Mode Dataset (Rich, Realistic, Instantly Usable)
# ---------------------------------------------------------------------------


DEMO_JOB_INPUT = {
    "company_name": "NovaFlow AI",
    "role_title": "Senior Backend Engineer (Python & AI Infrastructure)",
    "experience_level": "Senior (4–7 years)",
    "location_mode": "Hybrid — Bengaluru / Remote (India)",
    "raw_jd": (
        "We need a strong backend ninja who can build fast APIs and AI agent workflows in Python. "
        "Must know FastAPI or Flask, PostgreSQL, Redis, Docker, and have shipped LLM/RAG systems to production "
        "with OpenAI or Gemini. Need someone who owns features end-to-end, writes clean async code, "
        "and works well with product designers. Bonus if you know Kubernetes, OpenTelemetry, vector DBs "
        "(pgvector/Qdrant), or eval harnesses. Experience scaling to 1M+ requests/day is a huge plus. "
        "Fast-paced startup, high ownership, equity included."
    ),
}

DEMO_JOB_STUDIO_OUTPUT: dict[str, Any] = {
    "job_title": "Senior Backend Engineer — Python & AI Infrastructure",
    "headline": "Architect the low-latency Python & Gemini agent backbone powering workflow automation for thousands of teams.",
    "summary": (
        "NovaFlow AI is looking for a Senior Backend Engineer to design, ship, and scale our core APIs "
        "and production LLM orchestration layer. You will own high-leverage services end-to-end—from data "
        "modeling in PostgreSQL to evaluation harnesses that keep our AI agents reliable in the wild."
    ),
    "about_role": (
        "You will join a compact product engineering pod working directly with founders, ML engineers, "
        "and product designers. Rather than tossing tickets over a wall, you will shape technical specs, "
        "measure real-world latency and accuracy, and mentor peers on resilient backend engineering."
    ),
    "responsibilities": [
        "Design and operate high-throughput async Python services (FastAPI/Flask) handling 1M+ daily requests.",
        "Build and harden production LLM/RAG orchestration pipelines using Gemini/OpenAI APIs with structured outputs.",
        "Optimize PostgreSQL schemas, Redis caching strategies, and background task queues for sub-250ms p95 API latency.",
        "Containerize services with Docker and collaborate on observability, structured logging, and incident response.",
        "Partner with product designers and founders to translate ambiguous workflow problems into reliable, shipped features.",
        "Establish automated evaluation pipelines and guardrail checks to catch prompt regressions before release.",
    ],
    "requirements": [
        "4–7 years of professional backend engineering experience with production Python.",
        "Deep hands-on expertise with FastAPI or Flask, REST API design, and async concurrency patterns.",
        "Strong relational database modeling and performance tuning in PostgreSQL alongside Redis caching.",
        "Proven experience shipping at least one LLM or RAG feature to production (Gemini, OpenAI, or equivalent).",
        "Solid containerization fundamentals with Docker and CI/CD best practices.",
        "Track record of end-to-end ownership: scoping, shipping, monitoring, and iterating based on user impact.",
    ],
    "nice_to_haves": [
        "Hands-on experience with Kubernetes deployments and autoscaling.",
        "Familiarity with observability tooling such as OpenTelemetry, Prometheus, or Grafana.",
        "Practical usage of vector databases (pgvector, Qdrant, Pinecone) and hybrid retrieval.",
        "Experience building automated LLM evaluation harnesses or red-teaming suites.",
        "Prior experience scaling multi-tenant SaaS systems past 1M+ requests/day.",
    ],
    "benefits": [
        "Hybrid flexibility in Bengaluru or Remote anywhere in India with async-first core hours.",
        "Meaningful early-stage equity grant alongside competitive cash compensation.",
        "Annual learning & AI tooling stipend covering APIs, conferences, and hardware upgrades.",
        "Comprehensive health insurance for you and dependents plus generous recharge leave.",
    ],
    "compensation_band_hint": (
        "Add a transparent INR CTC + equity range before publishing—postings with explicit salary bands "
        "typically convert 35–45% more qualified senior applications."
    ),
    "polished_posting_markdown": (
        "# Senior Backend Engineer — Python & AI Infrastructure\n"
        "**Company:** NovaFlow AI  \n"
        "**Level:** Senior (4–7 years)  \n"
        "**Location:** Hybrid — Bengaluru / Remote (India)\n\n"
        "> Architect the low-latency Python & Gemini agent backbone powering workflow automation for thousands of teams.\n\n"
        "## About the Role\n"
        "NovaFlow AI is looking for a Senior Backend Engineer to design, ship, and scale our core APIs and "
        "production LLM orchestration layer. You will join a compact product engineering pod working directly "
        "with founders, ML engineers, and product designers—owning services from architecture through production reliability.\n\n"
        "## What You'll Own\n"
        "- Design and operate high-throughput async Python services (FastAPI/Flask) handling 1M+ daily requests.\n"
        "- Build and harden production LLM/RAG orchestration pipelines using Gemini/OpenAI APIs with structured outputs.\n"
        "- Optimize PostgreSQL schemas, Redis caching strategies, and background task queues for sub-250ms p95 latency.\n"
        "- Containerize services with Docker and drive observability, structured logging, and incident response.\n"
        "- Establish automated evaluation pipelines and guardrails to catch prompt/model regressions before release.\n"
        "- Partner closely with product designers and founders to ship end-to-end features with measurable customer impact.\n\n"
        "## What We're Looking For (Must-Have)\n"
        "- 4–7 years of professional backend engineering experience with production Python.\n"
        "- Deep hands-on expertise with FastAPI or Flask, REST API design, and async concurrency.\n"
        "- Strong PostgreSQL modeling/tuning and Redis caching experience.\n"
        "- Proven experience shipping LLM or RAG features to production (Gemini, OpenAI, or equivalent).\n"
        "- Solid Docker containerization and CI/CD fundamentals.\n"
        "- Demonstrated end-to-end ownership from design doc to live production metrics.\n\n"
        "## Bonus Signals (Nice-to-Have)\n"
        "- Kubernetes orchestration and production autoscaling.\n"
        "- OpenTelemetry tracing, Prometheus/Grafana dashboards, or SLO engineering.\n"
        "- Vector databases (pgvector, Qdrant) and hybrid semantic/keyword retrieval.\n"
        "- Automated LLM evaluation harnesses or regression datasets.\n"
        "- Experience scaling workloads to 1M+ requests/day.\n\n"
        "## How We Work & Benefits\n"
        "- Hybrid in Bengaluru or Remote across India with async-friendly collaboration.\n"
        "- Meaningful equity grant paired with competitive market compensation *(insert INR band here)*.\n"
        "- Annual learning, conference, and AI tooling budget.\n"
        "- Comprehensive health coverage and flexible recharge time off.\n\n"
        "## Equal Opportunity Note\n"
        "We care about craft, curiosity, and real impact—not pedigree. If you meet most of the must-haves "
        "and have built reliable backend systems, we'd love to hear from you."
    ),
    "bias_check_notes": [
        "Replaced exclusionary buzzword 'backend ninja' with outcome-based title 'Senior Backend Engineer'.",
        "Clarified 'fast-paced startup' into concrete ownership & collaboration expectations so diverse senior candidates self-select accurately.",
        "Separated true Must-Haves from Nice-to-Haves to reduce unnecessary drop-off from qualified applicants.",
    ],
    "platforms": [
        {
            "name": "Wellfound (AngelList Talent)",
            "tier": "Primary",
            "category": "Startup Board",
            "reason": "Highest signal-to-noise ratio in India for equity-bearing startup roles where engineers want high ownership and direct founder access.",
            "posting_tip": "Lead with the equity bracket and mention real LLM/agent production scale in the first two lines.",
            "estimated_fit_score": 96,
        },
        {
            "name": "LinkedIn Jobs & Targeted InMail",
            "tier": "Primary",
            "category": "Professional Network",
            "reason": "Strongest reach for passive 4–7 yr Python engineers in Bengaluru and remote-India hubs currently working in SaaS/AI teams.",
            "posting_tip": "Pair the job post with 3 screening questions (FastAPI/Flask prod scale, Postgres, shipped LLM system).",
            "estimated_fit_score": 92,
        },
        {
            "name": "Instahyre / Cutshort",
            "tier": "High-ROI",
            "category": "Curated Tech Talent",
            "reason": "Built specifically for Indian product-startup hiring with pre-vetted backend profiles and faster response rates than mass portals.",
            "posting_tip": "Filter by FastAPI + PostgreSQL + AI/GenAI tags and batch-message top 25 active profiles on Day 1.",
            "estimated_fit_score": 89,
        },
        {
            "name": "GitHub / AI Engineering Communities",
            "tier": "Niche",
            "category": "Developer Community",
            "reason": "Surfaces builders who have actually shipped open-source RAG pipelines, FastAPI templates, or Gemini evaluation scripts.",
            "posting_tip": "Share the polished JD in Bengaluru Python/GenAI meetups, Discord servers, and 'Who's Hiring' threads with an engineering challenge preview.",
            "estimated_fit_score": 84,
        },
        {
            "name": "Naukri (Curated Tech Search)",
            "tier": "High-ROI",
            "category": "Broad Talent Pool",
            "reason": "Massive active supply of Python/backend engineers across India, useful for expanding pipeline volume rapidly if needed.",
            "posting_tip": "Use strict boolean filters ('FastAPI' AND 'PostgreSQL' AND ('LLM' OR 'RAG' OR 'OpenAI' OR 'Gemini')) to prevent resume flooding.",
            "estimated_fit_score": 76,
        },
    ],
    "rubric": {
        "must_haves": [
            {
                "skill": "Production Python & FastAPI/Flask",
                "weight": 25,
                "description": "4+ years shipping async REST APIs and microservices in Python.",
            },
            {
                "skill": "PostgreSQL & Redis Architecture",
                "weight": 20,
                "description": "Schema design, query optimization, indexing, and Redis caching/queues.",
            },
            {
                "skill": "Shipped LLM / RAG Systems",
                "weight": 25,
                "description": "Real production feature using Gemini, OpenAI, or equivalent with reliability/cost controls.",
            },
            {
                "skill": "Docker & CI/CD Delivery",
                "weight": 10,
                "description": "Containerized deployments, automated testing, and reliable release workflows.",
            },
        ],
        "nice_to_haves": [
            {
                "skill": "Vector DBs (pgvector/Qdrant)",
                "weight": 7,
                "description": "Semantic or hybrid retrieval experience in production.",
            },
            {
                "skill": "Kubernetes & Autoscaling",
                "weight": 5,
                "description": "Running and scaling workloads in K8s clusters.",
            },
            {
                "skill": "OpenTelemetry & Eval Harnesses",
                "weight": 8,
                "description": "Tracing, latency SLOs, or automated LLM evaluation pipelines.",
            },
        ],
    },
}

DEMO_CANDIDATES: list[dict[str, Any]] = [
    {
        "source_id": "demo_1",
        "filename": "Aarav_Mehta_Senior_Backend.pdf",
        "candidate_name": "Aarav Mehta",
        "email": "aarav.mehta@example.com",
        "current_title": "Senior Backend Engineer @ PulseStack",
        "years_experience": "6 yrs",
        "location": "Bengaluru, India",
        "match_score": 93,
        "status": "Top Pick",
        "executive_summary": (
            "Exceptional match with 6 years of Python/FastAPI backend architecture and two shipped "
            "production RAG/agent platforms serving 2.4M daily API requests. Strong PostgreSQL/Redis "
            "depth and practical LLM evaluation experience."
        ),
        "standout_signal": "Cut LLM p95 latency from 4.8s to 1.1s and built a 350-case automated eval suite.",
        "recommended_next_step": "Fast-track directly to Hiring Manager & System Design screen.",
        "score_breakdown": {
            "must_have_score": 96,
            "nice_to_have_score": 88,
            "experience_score": 94,
            "impact_score": 95,
        },
        "skills_matched": [
            "Python",
            "FastAPI",
            "PostgreSQL",
            "Redis",
            "Docker",
            "LLM/RAG Production",
            "Qdrant",
            "OpenTelemetry",
            "Kubernetes",
            "Eval Harnesses",
        ],
        "skills_missing": ["Direct Gemini SDK (used OpenAI & Anthropic)"],
        "rubric_checks": [
            {"criterion": "Production Python & FastAPI/Flask", "type": "must_have", "met": "Met", "note": "Led FastAPI async core handling 2.4M req/day with 99.96% uptime."},
            {"criterion": "PostgreSQL & Redis Architecture", "type": "must_have", "met": "Met", "note": "Partitioned Postgres tables and Redis Streams worker queues."},
            {"criterion": "Shipped LLM / RAG Systems", "type": "must_have", "met": "Met", "note": "Built production customer-support agent with structured JSON guardrails."},
            {"criterion": "Docker & CI/CD Delivery", "type": "must_have", "met": "Met", "note": "Standardized multi-stage Docker builds and GitHub Actions pipelines."},
            {"criterion": "Vector DBs (pgvector/Qdrant)", "type": "nice_to_have", "met": "Met", "note": "Hybrid BM25 + Qdrant retrieval improved recall by 27%."},
            {"criterion": "Kubernetes & Autoscaling", "type": "nice_to_have", "met": "Partial", "note": "Collaborated on EKS Helm charts; not primary cluster owner."},
            {"criterion": "OpenTelemetry & Eval Harnesses", "type": "nice_to_have", "met": "Met", "note": "Maintained 350-case golden regression suite with OTel traces."},
        ],
        "strengths": [
            "Direct 1:1 overlap with our stack: async FastAPI, PostgreSQL, Redis Streams, Docker, and Qdrant.",
            "Quantified production impact on both backend throughput (2.4M req/day) and AI cost/latency (-42% token spend).",
            "Rare combination of backend reliability discipline and structured LLM evaluation harnesses.",
        ],
        "red_flags": [
            "Has shipped with OpenAI/Anthropic rather than Google Gemini SDK specifically (fast ramp-up expected).",
            "Kubernetes experience is collaborative rather than deep cluster administration.",
        ],
        "evidence_snippets": [
            {"label": "Production Scale", "quote": "Architected async FastAPI gateway scaling from 400k to 2.4M daily requests at sub-180ms p95 latency.", "relevance": "Directly meets 1M+ request scale requirement."},
            {"label": "AI Reliability", "quote": "Built automated 350-case LLM eval harness blocking prompt regressions in CI; reduced hallucinations by 31%.", "relevance": "Proves production-grade GenAI rigor, not toy prototypes."},
            {"label": "Gap Signal", "quote": "Integrated OpenAI GPT-4o and Claude Sonnet tool-calling pipelines with Redis caching.", "relevance": "Verify multi-provider abstraction & Gemini migration comfort."},
        ],
    },
    {
        "source_id": "demo_2",
        "filename": "Priya_Nair_Staff_Platform.pdf",
        "candidate_name": "Priya Nair",
        "email": "priya.nair@example.com",
        "current_title": "Lead Python Engineer @ FinGrid",
        "years_experience": "5.5 yrs",
        "location": "Remote (Kochi, India)",
        "match_score": 87,
        "status": "Top Pick",
        "executive_summary": (
            "Very strong backend owner with deep PostgreSQL tuning, Flask/FastAPI API engineering, "
            "and a live pgvector-backed compliance assistant powered by Gemini 2.0 Flash. "
            "High upside for a lean product pod."
        ),
        "standout_signal": "Already shipped Gemini + pgvector document triage in production for 18,000+ SMB users.",
        "recommended_next_step": "Schedule 45-min technical & product-sense interview.",
        "score_breakdown": {
            "must_have_score": 91,
            "nice_to_have_score": 76,
            "experience_score": 88,
            "impact_score": 89,
        },
        "skills_matched": [
            "Python",
            "FastAPI",
            "Flask",
            "PostgreSQL",
            "pgvector",
            "Redis",
            "Docker",
            "Gemini API",
            "RAG",
        ],
        "skills_missing": ["Kubernetes", "OpenTelemetry", "Formal Eval Harnesses"],
        "rubric_checks": [
            {"criterion": "Production Python & FastAPI/Flask", "type": "must_have", "met": "Met", "note": "5+ years across Flask monolith modernization to FastAPI microservices."},
            {"criterion": "PostgreSQL & Redis Architecture", "type": "must_have", "met": "Met", "note": "Designed high-write ledger schema; cut slow queries by 68%."},
            {"criterion": "Shipped LLM / RAG Systems", "type": "must_have", "met": "Met", "note": "Built Gemini Flash document extraction & pgvector Q&A workflow."},
            {"criterion": "Docker & CI/CD Delivery", "type": "must_have", "met": "Met", "note": "Containerized services deployed on Cloud Run & ECS."},
            {"criterion": "Vector DBs (pgvector/Qdrant)", "type": "nice_to_have", "met": "Met", "note": "Used pgvector HNSW indexes over 1.2M compliance chunks."},
            {"criterion": "Kubernetes & Autoscaling", "type": "nice_to_have", "met": "Missing", "note": "Managed container deployments via ECS/Cloud Run instead."},
            {"criterion": "OpenTelemetry & Eval Harnesses", "type": "nice_to_have", "met": "Partial", "note": "Added Datadog logs; LLM evals relied on manual QA sampling."},
        ],
        "strengths": [
            "Direct hands-on production experience with Google Gemini Flash + pgvector in a real B2B SaaS setting.",
            "Standout PostgreSQL depth including zero-downtime migrations and HNSW indexing.",
            "Proven cross-functional collaboration partnering directly with product designers on workflow latency.",
        ],
        "red_flags": [
            "LLM quality checks were mostly manual QA rather than automated eval harnesses—worth probing.",
            "No production Kubernetes experience listed (used ECS/Cloud Run).",
        ],
        "evidence_snippets": [
            {"label": "Gemini Production", "quote": "Shipped Gemini-powered document classifier and RAG helper with pgvector serving 18,000 active SMB accounts.", "relevance": "Immediate plug-and-play relevance to our AI stack."},
            {"label": "Database Craft", "quote": "Re-indexed multi-tenant PostgreSQL ledger reducing p99 checkout latency from 920ms to 290ms.", "relevance": "Demonstrates deep SQL tuning skill."},
            {"label": "Gap Signal", "quote": "Reviewed weekly hallucination logs manually with customer ops to tune system prompts.", "relevance": "Probe how she would design automated eval gates."},
        ],
    },
    {
        "source_id": "demo_3",
        "filename": "Rohan_Kulkarni_Backend.txt",
        "candidate_name": "Rohan Kulkarni",
        "email": "rohan.kulkarni@example.com",
        "current_title": "Backend Engineer II @ CloudCart",
        "years_experience": "4 yrs",
        "location": "Pune, India",
        "match_score": 74,
        "status": "Strong Potential",
        "executive_summary": (
            "Solid core Python/Django/FastAPI engineer with strong Redis caching and Docker skills "
            "at e-commerce scale, but LLM exposure is limited to an internal hackathon prototype rather "
            "than a customer-facing production system."
        ),
        "standout_signal": "Operated peak flash-sale traffic of 1.8M req/day with strong Redis locking patterns.",
        "recommended_next_step": "Keep in review queue; run a quick 20-min recruiter phone screen on AI depth.",
        "score_breakdown": {
            "must_have_score": 73,
            "nice_to_have_score": 61,
            "experience_score": 79,
            "impact_score": 82,
        },
        "skills_matched": ["Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Kubernetes", "CI/CD"],
        "skills_missing": ["Production LLM/RAG", "Vector DBs", "Eval Harnesses"],
        "rubric_checks": [
            {"criterion": "Production Python & FastAPI/Flask", "type": "must_have", "met": "Met", "note": "4 years building Python APIs with FastAPI and Django REST."},
            {"criterion": "PostgreSQL & Redis Architecture", "type": "must_have", "met": "Met", "note": "Strong caching & distributed lock design for flash-sale spikes."},
            {"criterion": "Shipped LLM / RAG Systems", "type": "must_have", "met": "Partial", "note": "Built an internal Slack FAQ bot prototype; no live user traffic."},
            {"criterion": "Docker & CI/CD Delivery", "type": "must_have", "met": "Met", "note": "Maintained Docker Compose and GitLab CI workflows."},
            {"criterion": "Vector DBs (pgvector/Qdrant)", "type": "nice_to_have", "met": "Missing", "note": "No vector database listed."},
            {"criterion": "Kubernetes & Autoscaling", "type": "nice_to_have", "met": "Met", "note": "Configured HPA scaling rules during festive sale surges."},
            {"criterion": "OpenTelemetry & Eval Harnesses", "type": "nice_to_have", "met": "Partial", "note": "Used Prometheus/Grafana metrics; no LLM tracing."},
        ],
        "strengths": [
            "Strong high-concurrency backend fundamentals proven under 1.8M daily flash-sale requests.",
            "Hands-on Kubernetes HPA autoscaling and Prometheus monitoring—stronger infra muscle than typical apps.",
            "Clear ownership trajectory shipping payment/inventory APIs with zero P0 regressions.",
        ],
        "red_flags": [
            "No production customer-facing LLM/RAG system shipped yet (only internal prototype).",
            "At the lower boundary (4 yrs) for a Senior role expected to define AI infra architecture solo.",
        ],
        "evidence_snippets": [
            {"label": "Scale Evidence", "quote": "Scaled inventory reservation APIs (FastAPI + Redis) to sustain 1.8M requests/day during peak sales.", "relevance": "Strong distributed backend foundation."},
            {"label": "Gap Signal", "quote": "Built weekend hackathon Slack bot summarizing internal runbooks using OpenAI API.", "relevance": "Must verify readiness for production AI guardrails and evals."},
        ],
    },
    {
        "source_id": "demo_4",
        "filename": "Ananya_Verma_ML_Engineer.pdf",
        "candidate_name": "Ananya Verma",
        "email": "ananya.verma@example.com",
        "current_title": "Applied ML Engineer @ LexiLabs",
        "years_experience": "3.5 yrs",
        "location": "Bengaluru, India",
        "match_score": 68,
        "status": "Strong Potential",
        "executive_summary": (
            "Impressive applied GenAI and RAG evaluation specialist with Qdrant and structured-output "
            "experience, though lighter on heavy PostgreSQL/Redis distributed backend engineering "
            "and slightly under the 4-year senior bar."
        ),
        "standout_signal": "Deep expertise in hybrid RAG retrieval, reranking, and automated eval benchmarks.",
        "recommended_next_step": "Consider for AI-focused track or mid-level backend-ML hybrid role.",
        "score_breakdown": {
            "must_have_score": 66,
            "nice_to_have_score": 89,
            "experience_score": 61,
            "impact_score": 74,
        },
        "skills_matched": ["Python", "Flask", "LLM/RAG", "Qdrant", "Eval Harnesses", "Docker", "Gemini API"],
        "skills_missing": ["PostgreSQL Tuning", "Redis Queues", "Kubernetes", "1M+ req/day Scale"],
        "rubric_checks": [
            {"criterion": "Production Python & FastAPI/Flask", "type": "must_have", "met": "Partial", "note": "Primarily Flask model wrappers and async batch scripts."},
            {"criterion": "PostgreSQL & Redis Architecture", "type": "must_have", "met": "Missing", "note": "Minimal SQL modeling; relied on MongoDB and S3."},
            {"criterion": "Shipped LLM / RAG Systems", "type": "must_have", "met": "Met", "note": "Owned hybrid RAG retrieval and prompt evaluation in production."},
            {"criterion": "Docker & CI/CD Delivery", "type": "must_have", "met": "Met", "note": "Packaged inference services in Docker for Cloud Build."},
            {"criterion": "Vector DBs (pgvector/Qdrant)", "type": "nice_to_have", "met": "Met", "note": "Deep Qdrant tuning and BGE reranking pipelines."},
            {"criterion": "Kubernetes & Autoscaling", "type": "nice_to_have", "met": "Missing", "note": "No Kubernetes experience listed."},
            {"criterion": "OpenTelemetry & Eval Harnesses", "type": "nice_to_have", "met": "Met", "note": "Built Ragas + custom rubric eval dashboard."},
        ],
        "strengths": [
            "Top-tier RAG accuracy, reranking, and automated eval harness expertise matching our AI goals.",
            "Hands-on experience with Gemini structured outputs and prompt latency tuning.",
            "Strong product intuition translating legal-tech user feedback into retrieval fixes.",
        ],
        "red_flags": [
            "No meaningful PostgreSQL optimization or Redis queueing experience listed on resume.",
            "Total experience is 3.5 yrs focused on ML pipelines rather than high-throughput multi-tenant APIs.",
        ],
        "evidence_snippets": [
            {"label": "RAG Depth", "quote": "Designed hybrid BM25 + Qdrant RAG pipeline with Ragas evals lifting citation precision from 64% to 88%.", "relevance": "Strongest AI evaluation background in the batch."},
            {"label": "Gap Signal", "quote": "Stored document metadata in MongoDB and deployed lightweight Flask endpoints for 12k internal queries/day.", "relevance": "Significant gap vs. Postgres/Redis high-throughput core API needs."},
        ],
    },
    {
        "source_id": "demo_5",
        "filename": "Siddharth_Rao_Java_Lead.pdf",
        "candidate_name": "Siddharth Rao",
        "email": "siddharth.rao@example.com",
        "current_title": "Senior Software Engineer @ CoreBank IT",
        "years_experience": "7 yrs",
        "location": "Hyderabad, India",
        "match_score": 44,
        "status": "Reject",
        "executive_summary": (
            "Experienced enterprise Java/Spring Boot backend engineer with strong relational database "
            "discipline, but virtually no production Python, FastAPI/Flask, or AI/LLM experience."
        ),
        "standout_signal": "Solid banking-grade PostgreSQL/Oracle reliability, but major stack mismatch.",
        "recommended_next_step": "Send warm rejection; keep note for future Java/enterprise roles.",
        "score_breakdown": {
            "must_have_score": 38,
            "nice_to_have_score": 29,
            "experience_score": 58,
            "impact_score": 55,
        },
        "skills_matched": ["PostgreSQL", "Docker", "REST APIs", "Kubernetes"],
        "skills_missing": ["Production Python", "FastAPI/Flask", "Redis", "LLM/RAG", "Vector DBs", "Eval Harnesses"],
        "rubric_checks": [
            {"criterion": "Production Python & FastAPI/Flask", "type": "must_have", "met": "Missing", "note": "7 yrs Java/Spring Boot; Python listed only for small test scripts."},
            {"criterion": "PostgreSQL & Redis Architecture", "type": "must_have", "met": "Partial", "note": "Strong Postgres/Oracle SQL; no Redis caching/queues."},
            {"criterion": "Shipped LLM / RAG Systems", "type": "must_have", "met": "Missing", "note": "No AI, LLM, or RAG projects anywhere on resume."},
            {"criterion": "Docker & CI/CD Delivery", "type": "must_have", "met": "Met", "note": "Jenkins + Docker enterprise release pipelines."},
            {"criterion": "Vector DBs (pgvector/Qdrant)", "type": "nice_to_have", "met": "Missing", "note": "None listed."},
            {"criterion": "Kubernetes & Autoscaling", "type": "nice_to_have", "met": "Partial", "note": "Basic OpenShift deployment familiarity."},
            {"criterion": "OpenTelemetry & Eval Harnesses", "type": "nice_to_have", "met": "Missing", "note": "No OpenTelemetry or LLM eval experience."},
        ],
        "strengths": [
            "Strong enterprise database transaction safety and regulatory audit habits.",
            "7 years of senior API delivery and CI/CD ownership in mission-critical systems.",
            "Mentored junior engineers on code quality and unit testing.",
        ],
        "red_flags": [
            "Zero production Python backend (FastAPI/Flask) experience despite it being a core must-have.",
            "No LLM/RAG or AI engineering exposure—high ramp-up risk for a lean startup.",
        ],
        "evidence_snippets": [
            {"label": "Stack Mismatch", "quote": "Developed Spring Boot microservices in Java 17 backed by Oracle and PostgreSQL for payment settlements.", "relevance": "Strong engineering, wrong primary runtime."},
            {"label": "Gap Signal", "quote": "Skills: Java, Spring, Hibernate, Maven, Jenkins, Docker, Python (scripting).", "relevance": "Python is not production-grade per resume."},
        ],
    },
    {
        "source_id": "demo_6",
        "filename": "Kabir_Joshi_Frontend_Dev.txt",
        "candidate_name": "Kabir Joshi",
        "email": "kabir.joshi@example.com",
        "current_title": "Frontend Developer @ PixelWave",
        "years_experience": "2 yrs",
        "location": "Mumbai, India",
        "match_score": 29,
        "status": "Reject",
        "executive_summary": (
            "Promising junior React/Next.js frontend developer with clean UI polish and a weekend "
            "chatbot tutorial project, but does not meet seniority, backend Python, or database requirements."
        ),
        "standout_signal": "Strong frontend UI craft, but clearly misaligned with Senior Backend & AI Infra role.",
        "recommended_next_step": "Send polite rejection and retain for future Frontend Engineer openings.",
        "score_breakdown": {
            "must_have_score": 20,
            "nice_to_have_score": 15,
            "experience_score": 28,
            "impact_score": 45,
        },
        "skills_matched": ["REST API Integration", "Docker (basic)"],
        "skills_missing": ["Senior Python", "FastAPI/Flask", "PostgreSQL", "Redis", "Production LLM/RAG", "4–7 yrs Exp"],
        "rubric_checks": [
            {"criterion": "Production Python & FastAPI/Flask", "type": "must_have", "met": "Missing", "note": "Primary stack is TypeScript, React, and Tailwind CSS."},
            {"criterion": "PostgreSQL & Redis Architecture", "type": "must_have", "met": "Missing", "note": "Only used Firebase/Supabase as a frontend consumer."},
            {"criterion": "Shipped LLM / RAG Systems", "type": "must_have", "met": "Missing", "note": "Completed a basic ChatGPT wrapper tutorial project."},
            {"criterion": "Docker & CI/CD Delivery", "type": "must_have", "met": "Partial", "note": "Deployed frontends via Vercel; basic Dockerfile knowledge."},
            {"criterion": "Vector DBs (pgvector/Qdrant)", "type": "nice_to_have", "met": "Missing", "note": "None listed."},
            {"criterion": "Kubernetes & Autoscaling", "type": "nice_to_have", "met": "Missing", "note": "None listed."},
            {"criterion": "OpenTelemetry & Eval Harnesses", "type": "nice_to_have", "met": "Missing", "note": "None listed."},
        ],
        "strengths": [
            "Clean React/Next.js UX delivery and enthusiasm for AI-powered product experiences.",
            "Self-motivated builder who ships side projects quickly.",
            "Clear, concise resume formatting with live portfolio links.",
        ],
        "red_flags": [
            "Only 2 years of frontend-focused experience vs. 4–7 yrs Senior Backend requirement.",
            "Missing core Python, PostgreSQL, Redis, and production LLM infrastructure skills.",
        ],
        "evidence_snippets": [
            {"label": "Role Mismatch", "quote": "Built responsive dashboards in Next.js, TypeScript, and Tailwind consuming REST APIs.", "relevance": "Frontend specialist rather than backend systems engineer."},
            {"label": "Gap Signal", "quote": "Side Project: Built a PDF Q&A chatbot following a LangChain YouTube tutorial.", "relevance": "Does not reflect production backend AI engineering."},
        ],
    },
]

DEMO_COHORT_INSIGHT = (
    "Strong top-of-funnel signal: 2 of 6 candidates (Aarav Mehta & Priya Nair) clear every core must-have "
    "with verified production LLM systems. Biggest batch-wide separator is automated LLM evaluation discipline "
    "combined with high-throughput PostgreSQL/Redis ownership."
)


def build_demo_interview_prep(candidate: dict[str, Any], job_title: str, company_name: str, recruiter_name: str) -> dict[str, Any]:
    name = candidate.get("candidate_name") or "Candidate"
    first_name = name.split()[0]
    gaps = candidate.get("skills_missing") or []
    red_flags = candidate.get("red_flags") or []
    strengths = candidate.get("strengths") or []
    primary_gap = gaps[0] if gaps else (red_flags[0] if red_flags else "production scaling trade-offs")
    second_gap = gaps[1] if len(gaps) > 1 else (red_flags[0] if red_flags else "observability & failure recovery")
    highlight = candidate.get("standout_signal") or (strengths[0] if strengths else "your recent backend work")

    return {
        "interviewer_focus_note": (
            f"Verify depth around '{primary_gap}' and '{second_gap}' early in the loop. "
            f"{name} already shows strong momentum on: {highlight}"
        ),
        "questions": [
            {
                "category": "Gap Probe",
                "difficulty": "High Signal",
                "target_gap": primary_gap,
                "question": (
                    f"We noticed your recent stack leaned lightly on {primary_gap}. If you joined our "
                    f"{job_title} team tomorrow, how would you design around that gap in your first 30 days "
                    "while keeping p95 latency and reliability tight?"
                ),
                "what_good_looks_like": (
                    "Acknowledge the gap honestly, transfer adjacent fundamentals (rate limiting, schema hygiene, "
                    "structured outputs, or retry/backoff), and outline a concrete benchmark-first migration plan."
                ),
                "follow_up_probe": "What failure mode would hit you first at 10× traffic, and what metric would alert you before customers noticed?",
            },
            {
                "category": "Technical Deep Dive",
                "difficulty": "Core",
                "target_gap": second_gap,
                "question": (
                    f"Walk us through the nastiest production bottleneck or regression you debugged recently—and "
                    f"how you would harden it specifically against {second_gap}."
                ),
                "what_good_looks_like": (
                    "Structured root-cause reasoning using traces/logs, clear trade-off articulation (cost vs. latency vs. accuracy), "
                    "and a preventive CI check or automated guardrail added afterward."
                ),
                "follow_up_probe": "If you had to cut infra or token cost by 40% without hurting quality, what would you measure and change first?",
            },
            {
                "category": "Behavioral",
                "difficulty": "Stretch",
                "target_gap": red_flags[0] if red_flags else "Cross-functional ownership & ambiguity",
                "question": (
                    "Tell me about a time a product idea sounded exciting on paper, but engineering reality forced "
                    "a tough scope cut. How did you align founders/designers and still ship something valuable?"
                ),
                "what_good_looks_like": (
                    "Low-ego collaboration, framing trade-offs around user outcomes rather than dogma, "
                    "and evidence of iterative shipping with post-launch metrics."
                ),
                "follow_up_probe": "Looking back, would you push back earlier—and what signal would trigger that?",
            },
        ],
        "invite_email_subject": f"Interview Invitation — {job_title} at {company_name}",
        "invite_email_body": (
            f"Hi {first_name},\n\n"
            f"Thank you for applying for the {job_title} role at {company_name}! Our team reviewed your background "
            f"and was genuinely impressed by what you've built—especially {highlight.rstrip('.')}.\n\n"
            f"We'd love to invite you to a 45-minute technical & workflow conversation to dive into your architecture "
            f"decisions, how you think about reliability, and what you'd be excited to own with us.\n\n"
            f"Could you reply with 2–3 time slots that work best for you over the next three business days? "
            f"We'll share the calendar invite and prep note right away.\n\n"
            f"Warm regards,\n"
            f"{recruiter_name}\n"
            f"Talent & Engineering Hiring · {company_name}"
        ),
        "warm_rejection_subject": f"Update on your {job_title} application — {company_name}",
        "warm_rejection_body": (
            f"Hi {first_name},\n\n"
            f"Thank you for taking the time to share your profile for the {job_title} role at {company_name}. "
            f"We appreciated seeing your experience around {highlight.rstrip('.')}.\n\n"
            f"For this specific opening, we are moving forward with candidates whose recent hands-on work aligns "
            f"more closely with our immediate priorities around {primary_gap}. That said, we'd love to keep your "
            f"profile in our active talent circle and reach out as soon as a closer match opens up.\n\n"
            f"Wishing you the very best in your search,\n"
            f"{recruiter_name}\n"
            f"{company_name}"
        ),
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status", methods=["GET"])
def api_status():
    api_key = get_api_key()
    return jsonify(
        {
            "gemini_configured": bool(api_key),
            "model": MODEL_NAME,
            "demo_mode_available": True,
            "server_time": datetime.now(timezone.utc).isoformat(),
        }
    )


@app.route("/api/demo-data", methods=["GET"])
def api_demo_data():
    """Return full end-to-end sample workflow so hackathon judges can explore immediately."""
    return jsonify(
        {
            "job_input": DEMO_JOB_INPUT,
            "job_studio": DEMO_JOB_STUDIO_OUTPUT,
            "candidates": DEMO_CANDIDATES,
            "cohort_insight": DEMO_COHORT_INSIGHT,
            "metrics": compute_batch_metrics(DEMO_CANDIDATES),
            "source": "demo",
        }
    )


@app.route("/api/sample-files", methods=["GET"])
def api_sample_files():
    """List physical sample resume files in sample_resumes/ for drag-and-drop testing."""
    files = []
    if SAMPLE_RESUMES_DIR.exists():
        for p in sorted(SAMPLE_RESUMES_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS:
                files.append({"name": p.name, "size_kb": round(p.stat().st_size / 1024, 1)})
    return jsonify({"files": files})


@app.route("/api/job-studio", methods=["POST"])
def api_job_studio():
    """Transform a raw JD into a polished posting, platform picks, and evaluation rubric."""
    payload = request.get_json(silent=True) or {}
    raw_jd = (payload.get("raw_jd") or "").strip()[:MAX_JD_CHARS]
    role_title = (payload.get("role_title") or "").strip()
    experience_level = (payload.get("experience_level") or "Mid-Senior (3–6 years)").strip()
    location_mode = (payload.get("location_mode") or "Hybrid / Remote").strip()
    company_name = (payload.get("company_name") or "Our Team").strip()
    force_demo = bool(payload.get("use_demo"))

    if not raw_jd and not force_demo:
        return jsonify({"error": "Please paste a raw Job Description (JD) to analyze."}), 400

    if force_demo or not get_api_key():
        demo_copy = json.loads(json.dumps(DEMO_JOB_STUDIO_OUTPUT))
        if role_title and not force_demo:
            demo_copy["job_title"] = role_title
        return jsonify(
            {
                "data": demo_copy,
                "source": "demo",
                "notice": (
                    None
                    if force_demo
                    else "Demo preview shown because GEMINI_API_KEY is not set in .env yet."
                ),
            }
        )

    system_instruction = (
        "You are an expert Staff Technical Recruiter and Employer Brand Strategist. "
        "Convert rough hiring-manager job descriptions into inclusive, compelling, ready-to-publish "
        "job postings, recommend the highest-ROI hiring platforms tailored specifically to the role "
        "and geography, and extract a crisp weighted Must-Have vs. Nice-to-Have resume screening rubric. "
        "Never fabricate fake salary numbers if none are provided. Be concrete and recruiter-practical."
    )
    prompt = f"""Analyze this role and return the structured Job Studio package.

Company: {company_name}
Role Title: {role_title or "(infer from JD)"}
Experience Level: {experience_level}
Location / Remote Preference: {location_mode}

Raw Job Description:
\"\"\"
{raw_jd}
\"\"\"

Requirements:
- Keep must_haves rubric weights summing to roughly 80 points and nice_to_haves summing to roughly 20 points.
- Recommend 4 to 5 platforms that specifically fit this role's domain, seniority, and location ({location_mode}). For example, include region-relevant boards like Naukri/Instahyre/Cutshort when India is mentioned, Wellfound for startups, GitHub/specialized communities for engineering/open-source, Dribbble/Behance for design, etc.
- Provide polished_posting_markdown ready to copy-paste straight onto LinkedIn or a careers page.
- In bias_check_notes, call out 2–3 real inclusive-language or clarity improvements you made.
"""
    try:
        result = call_gemini_structured(prompt, JobStudioOutput, system_instruction)
        return jsonify({"data": result, "source": "gemini"})
    except Exception as exc:
        return jsonify(
            {
                "error": f"Gemini API error while generating Job Studio output: {exc}",
                "hint": "Double-check GEMINI_API_KEY in .env or try Demo Mode.",
            }
        ), 502


def _screen_chunk(
    chunk: list[dict[str, str]],
    job_title: str,
    raw_jd: str,
    rubric: dict[str, Any],
) -> BatchScreeningResponse:
    rubric_text = json.dumps(rubric, indent=2) if rubric else "Infer balanced must-have and nice-to-have criteria from the JD."
    resume_blocks = []
    for item in chunk:
        resume_blocks.append(
            f"--- RESUME source_id={item['source_id']} | filename={item['filename']} ---\n"
            f"{item['text']}\n"
            f"--- END source_id={item['source_id']} ---"
        )
    joined_resumes = "\n\n".join(resume_blocks)

    system_instruction = (
        "You are a calibrated, evidence-driven Senior Recruiter evaluating a batch of resumes against a target role. "
        "Your scores MUST reflect strict factual evidence present in each resume—never hallucinate skills or experience. "
        "Differentiate scores meaningfully across candidates (avoid clustering everyone around 75). "
        "Use status labels strictly: 'Top Pick' (>=80), 'Strong Potential' (60-79), 'Reject' (<60). "
        "Quote short, faithful verbatim evidence snippets directly from each resume."
    )
    prompt = f"""Evaluate all {len(chunk)} candidate resumes below for the role: {job_title or 'Target Role'}.

JOB DESCRIPTION:
\"\"\"
{raw_jd[:MAX_JD_CHARS]}
\"\"\"

EVALUATION RUBRIC (Must-Have vs. Nice-to-Have):
{rubric_text}

CANDIDATE RESUMES:
{joined_resumes}

Instructions:
1. Return exactly {len(chunk)} evaluations matching every provided source_id verbatim.
2. Score strictly against the rubric criteria. Include one entry in rubric_checks for each criterion in the rubric.
3. Quote 2–4 concise evidence snippets verbatim (or near-verbatim) from each resume text.
4. Be honest about Red Flags / Gaps so the recruiter knows exactly what to verify.
5. Write a concise cohort_insight summarizing the pool quality and common gaps.
"""
    raw = call_gemini_structured(prompt, BatchScreeningResponse, system_instruction)
    return BatchScreeningResponse.model_validate(raw)


@app.route("/api/screen-resumes", methods=["POST"])
def api_screen_resumes():
    """Batch-screen uploaded PDF/TXT resumes against the active JD and rubric."""
    job_title = (request.form.get("job_title") or "").strip()
    raw_jd = (request.form.get("raw_jd") or "").strip()[:MAX_JD_CHARS]
    rubric_raw = (request.form.get("rubric_json") or "").strip()
    force_demo = (request.form.get("use_demo") or "").lower() in ("true", "1", "yes")

    try:
        rubric = json.loads(rubric_raw) if rubric_raw else {}
    except json.JSONDecodeError:
        rubric = {}

    if force_demo:
        return jsonify(
            {
                "candidates": DEMO_CANDIDATES,
                "cohort_insight": DEMO_COHORT_INSIGHT,
                "metrics": compute_batch_metrics(DEMO_CANDIDATES),
                "source": "demo",
            }
        )

    uploaded_files = request.files.getlist("files")
    parsed_resumes: list[dict[str, str]] = []
    extraction_errors: list[str] = []

    for idx, f in enumerate(uploaded_files):
        if not f or not f.filename:
            continue
        try:
            fname, text = extract_text_from_upload(f)
            parsed_resumes.append(
                {"source_id": f"upload_{idx}", "filename": fname, "text": text}
            )
        except Exception as exc:
            extraction_errors.append(str(exc))

    # Optional support for quick-pasted text resumes
    pasted_json = (request.form.get("pasted_resumes_json") or "").strip()
    if pasted_json:
        try:
            pasted_list = json.loads(pasted_json)
            for idx, item in enumerate(pasted_list):
                txt = (item.get("text") or "").strip()
                if txt:
                    parsed_resumes.append(
                        {
                            "source_id": f"paste_{idx}",
                            "filename": item.get("filename") or f"Pasted_Resume_{idx + 1}.txt",
                            "text": txt[:MAX_RESUME_CHARS],
                        }
                    )
        except json.JSONDecodeError:
            pass

    if not parsed_resumes:
        msg = "Please upload at least one readable PDF or TXT resume."
        if extraction_errors:
            msg += " Details: " + " | ".join(extraction_errors)
        return jsonify({"error": msg}), 400

    if not raw_jd:
        return jsonify({"error": "Please provide a Job Description (carry one over from Tab 1 or paste it here)."}), 400

    if not get_api_key():
        return jsonify(
            {
                "error": "GEMINI_API_KEY is not configured in .env yet.",
                "hint": "Paste your Gemini key into .env and restart Flask, or click 'Demo Mode (Sample Resumes & JD)' to explore immediately.",
            }
        ), 400

    id_to_filename = {r["source_id"]: r["filename"] for r in parsed_resumes}
    chunks = [
        parsed_resumes[i : i + BATCH_CHUNK_SIZE]
        for i in range(0, len(parsed_resumes), BATCH_CHUNK_SIZE)
    ]

    all_candidates: list[dict[str, Any]] = []
    cohort_insights: list[str] = []

    try:
        if len(chunks) == 1:
            res = _screen_chunk(chunks[0], job_title, raw_jd, rubric)
            chunk_results = [res]
        else:
            chunk_results = []
            with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
                futures = [pool.submit(_screen_chunk, ch, job_title, raw_jd, rubric) for ch in chunks]
                for fut in as_completed(futures):
                    chunk_results.append(fut.result())

        for res in chunk_results:
            if res.cohort_insight:
                cohort_insights.append(res.cohort_insight)
            for cand in res.candidates:
                d = cand.model_dump()
                d["match_score"] = max(0, min(100, int(d.get("match_score", 0))))
                d["status"] = normalize_status(d.get("status", ""), d["match_score"])
                d["filename"] = id_to_filename.get(d.get("source_id", ""), "Uploaded_Resume")
                all_candidates.append(d)

        all_candidates.sort(key=lambda c: c["match_score"], reverse=True)
        merged_insight = " ".join(cohort_insights[:2]).strip()
        if extraction_errors:
            merged_insight = (merged_insight + f" (Note: skipped {len(extraction_errors)} unreadable file(s).)").strip()

        return jsonify(
            {
                "candidates": all_candidates,
                "cohort_insight": merged_insight,
                "metrics": compute_batch_metrics(all_candidates),
                "warnings": extraction_errors,
                "source": "gemini",
            }
        )
    except Exception as exc:
        return jsonify(
            {
                "error": f"Gemini API error during batch screening: {exc}",
                "hint": "Check your GEMINI_API_KEY and network connection, or try Demo Mode.",
            }
        ), 502


@app.route("/api/interview-prep", methods=["POST"])
def api_interview_prep():
    """Generate 3 gap-targeted interview questions + personalized invite/rejection emails."""
    payload = request.get_json(silent=True) or {}
    candidate = payload.get("candidate") or {}
    job_title = (payload.get("job_title") or "Senior Backend Engineer").strip()
    raw_jd = (payload.get("raw_jd") or "").strip()[:MAX_JD_CHARS]
    company_name = (payload.get("company_name") or "NovaFlow AI").strip()
    recruiter_name = (payload.get("recruiter_name") or "Hiring Team").strip()
    interview_duration = (payload.get("interview_duration") or "45 minutes").strip()
    force_demo = bool(payload.get("use_demo"))

    if not candidate:
        return jsonify({"error": "Select a shortlisted candidate first."}), 400

    if force_demo or not get_api_key():
        return jsonify(
            {
                "data": build_demo_interview_prep(candidate, job_title, company_name, recruiter_name),
                "source": "demo",
                "notice": (
                    None
                    if force_demo
                    else "Sample interview pack generated because GEMINI_API_KEY is not set in .env yet."
                ),
            }
        )

    system_instruction = (
        "You are an expert Technical Hiring Manager and Executive Recruiter. "
        "Generate razor-sharp, role-specific interview questions that directly probe the real gaps "
        "and risks in a candidate's resume—never generic textbook trivia. "
        "Draft warm, human, ready-to-send outreach emails that cite genuine highlights from the candidate's profile."
    )
    prompt = f"""Prepare a tailored interview kit and outreach emails for this shortlisted candidate.

Company: {company_name}
Role: {job_title}
Recruiter Sender Name: {recruiter_name}
Interview Duration: {interview_duration}

Candidate Profile Analysis:
{json.dumps(candidate, indent=2)}

Job Description Context:
\"\"\"
{raw_jd}
\"\"\"

Requirements:
- Generate EXACTLY 3 tailored interview questions (mix of technical/system design/behavioral) that target the SPECIFIC gaps, red_flags, or missing skills found in this candidate's resume.
- Include what_good_looks_like and a sharp follow_up_probe for every question.
- Draft a warm, personalized interview invite email referencing at least one concrete strength/signal from their resume.
- Also draft a respectful warm rejection / talent-pool email in case the hiring manager decides not to proceed.
"""
    try:
        result = call_gemini_structured(prompt, InterviewPrepOutput, system_instruction)
        return jsonify({"data": result, "source": "gemini"})
    except Exception as exc:
        return jsonify(
            {
                "error": f"Gemini API error generating interview kit: {exc}",
                "hint": "Verify GEMINI_API_KEY in .env or switch to Demo Mode.",
            }
        ), 502


@app.route("/api/export-csv", methods=["POST"])
def api_export_csv():
    """Export shortlisted candidates to a clean, spreadsheet-safe CSV download."""
    payload = request.get_json(silent=True) or {}
    candidates = payload.get("candidates") or []
    job_title = (payload.get("job_title") or "Shortlist").strip()
    blind_mode = bool(payload.get("blind_mode"))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Rank",
            "Candidate",
            "Email",
            "Current Title",
            "Experience",
            "Location",
            "Match Score (%)",
            "AI Status",
            "Recruiter Decision",
            "Key Skills Matched",
            "Gaps / Missing Skills",
            "Top Strengths",
            "Red Flags",
            "Executive Summary",
            "Source File",
        ]
    )

    for idx, c in enumerate(candidates, start=1):
        display_name = f"Candidate #{idx:02d}" if blind_mode else c.get("candidate_name", "")
        display_email = "[Masked — Blind Mode]" if blind_mode else c.get("email", "")
        display_loc = "[Masked]" if blind_mode else c.get("location", "")
        writer.writerow(
            [
                idx,
                sanitize_csv_cell(display_name),
                sanitize_csv_cell(display_email),
                sanitize_csv_cell(c.get("current_title", "")),
                sanitize_csv_cell(c.get("years_experience", "")),
                sanitize_csv_cell(display_loc),
                sanitize_csv_cell(c.get("match_score", "")),
                sanitize_csv_cell(c.get("status", "")),
                sanitize_csv_cell(c.get("decision", "shortlisted").title()),
                sanitize_csv_cell(", ".join(c.get("skills_matched") or [])),
                sanitize_csv_cell(", ".join(c.get("skills_missing") or [])),
                sanitize_csv_cell(" | ".join(c.get("strengths") or [])),
                sanitize_csv_cell(" | ".join(c.get("red_flags") or [])),
                sanitize_csv_cell(c.get("executive_summary", "")),
                sanitize_csv_cell(c.get("filename", "")),
            ]
        )

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", job_title).strip("_").lower()[:40] or "shortlist"
    filename = f"hiresignal_{slug}_shortlist.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "true").lower() in ("true", "1", "yes")
    print(f"\nHireSignal AI running at http://127.0.0.1:{port}")
    print(f"Gemini API configured: {bool(get_api_key())} (model: {MODEL_NAME})\n")
    app.run(host="127.0.0.1", port=port, debug=debug)
