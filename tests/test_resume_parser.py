from datetime import date

from services.resume.parser import (PARSER_VERSION, parse_experience_years, parse_resume,
                                    render_for_embedding, to_profile)

RESUME = """Jordan Sample
jordan@example.com | 555-0100 | linkedin.com/in/jordansample | github.com/jordansample
LinkedIn | GitHub

SUMMARY
Machine learning engineer focused on retrieval systems.

EDUCATION
Master of Science in Computer Science, Example State University
Aug 2024 - May 2026
B.E. in Information Technology, Sample Institute of Technology

EXPERIENCE
Data Intern, Acme Corp
Jun 2025 – Aug 2025
- Built Python and SQL pipelines on AWS with Docker.
Analyst, Globex
Jan 2024 - Dec 2024
- Created dashboards in Tableau.

PROJECTS
Job matcher
- Used PyTorch and FastAPI with PostgreSQL.

TECHNICAL SKILLS:
Python, SQL, Docker, PyTorch
"""


def test_sections_in_order():
    doc = parse_resume(RESUME)
    assert [s.name for s in doc.sections] == ['summary', 'education', 'experience', 'projects', 'skills']
    assert doc.sections[-1].heading == 'TECHNICAL SKILLS'
    assert doc.parser_version == PARSER_VERSION


def test_contact_extracted_and_excluded_from_embedding():
    doc = parse_resume(RESUME)
    assert doc.contact.name == 'Jordan Sample'
    assert doc.contact.email == 'jordan@example.com'
    assert doc.contact.phone == '555-0100'
    assert any('github.com/jordansample' in l for l in doc.contact.links)
    text = render_for_embedding(doc)
    for leaked in ('Jordan', 'jordan@example.com', '555-0100', 'linkedin.com', 'LinkedIn'):
        assert leaked not in text
    assert text.startswith('SUMMARY')
    assert 'TECHNICAL SKILLS' in text


def test_skills_from_lexicon():
    names = [s.name for s in parse_resume(RESUME).skills]
    assert {'Python', 'SQL', 'Docker', 'PyTorch', 'FastAPI', 'PostgreSQL'} <= set(names)
    assert len(names) == len(set(names))
    assert all(s.source == 'lexicon' for s in parse_resume(RESUME).skills)


def test_experience_years_sums_months():
    doc = parse_resume(RESUME)
    assert abs(doc.experience_years - 1.2) < 0.1  # 3 + 12 months


def test_overlapping_ranges_merged():
    text = "Jan 2023 - Jun 2023\nMar 2023 - Dec 2023"
    assert parse_experience_years(text) == 1.0
    assert parse_experience_years("2021–2023") == 3.0
    assert parse_experience_years("06/2022 - 05/2023") == 1.0
    assert parse_experience_years("June 2024 to Present", today=date(2024, 12, 15)) == 0.6
    assert parse_experience_years("no dates here") is None


def test_degree_detection():
    edu = parse_resume(RESUME).education
    assert [e.degree for e in edu] == ['Master', 'B.E.']
    assert edu[0].field == 'Computer Science'
    assert 'University' in edu[0].school
    assert edu[1].raw.startswith('B.E.')


def test_to_profile_never_uses_header_as_summary():
    profile = to_profile(parse_resume(RESUME))
    assert profile['summary'].startswith('Machine learning engineer')
    assert 'jordan@example.com' not in profile['summary']
    assert profile['education'].startswith('Master of Science')
    no_summary = to_profile(parse_resume(RESUME.replace('SUMMARY\nMachine learning engineer focused on retrieval systems.\n', '')))
    assert no_summary['summary'] == ''
    assert 'Jordan' not in str(no_summary['summary'])
    empty = to_profile(parse_resume("Jordan Sample\nSKILLS\nPython"))
    assert empty['education'] == 'Not specified' and empty['experience_years'] == 0
