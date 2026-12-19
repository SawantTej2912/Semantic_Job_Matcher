#!/usr/bin/env python3
"""Generate docs/demo/sample_resume.pdf, a SYNTHETIC resume for the demo (fake name, example.com email, 555 phone).

Nothing here comes from a real person. Run: python scripts/make_demo_resume.py [output.pdf]
"""
import os
import sys

import fitz  # PyMuPDF

LINES = [
    "Alex Example",
    "alex@example.com | 555-0100 | 100 Example Avenue, Sampletown",
    "https://example.com/in/alex-example",
    "SUMMARY",
    "Backend and data engineer with several years of experience building Python services, data pipelines and APIs.",
    "SKILLS",
    "Python, SQL, PostgreSQL, Docker, Kubernetes, Airflow, Spark, AWS, FastAPI, Kafka, Redis, Git",
    "EXPERIENCE",
    "Senior Data Engineer, Acme Test Co    Jan 2021 - Present",
    "- Built Airflow pipelines moving 2 TB per day into a PostgreSQL warehouse",
    "- Designed FastAPI services deployed on Kubernetes with Docker images",
    "- Mentored four engineers and led the migration from batch to Kafka streaming",
    "Software Engineer, Example Systems Inc    Jun 2018 - Dec 2020",
    "- Developed Python and SQL reporting tools used by 200 analysts",
    "- Reduced Spark job runtime by 40 percent through partition tuning",
    "PROJECTS",
    "Job Alert Bot - Python, Redis, AWS Lambda",
    "- Sends daily digests of new postings by email",
    "EDUCATION",
    "B.S. Computer Science, Example University, 2018",
]


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "docs", "demo", "sample_resume.pdf")
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in LINES:
        page.insert_text((72, y), line, fontsize=10)
        y += 15
    doc.save(out, deflate=True)
    doc.close()
    print(f"wrote {os.path.normpath(out)} ({os.path.getsize(out)} bytes)")


if __name__ == "__main__":
    main()
