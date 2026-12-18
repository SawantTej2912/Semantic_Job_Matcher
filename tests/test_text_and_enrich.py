import pytest

from services.ingestion.enrich import infer_seniority, normalize_workplace_type
from services.ingestion.skills import extract_skills, normalize_skill
from services.ingestion.text import html_to_sections, html_to_text, looks_english, unescape_html


def test_html_to_text_and_sections():
    html = ('<p>We build things.</p><h3>Requirements</h3><ul><li>5 years Python</li><li>SQL</li></ul>'
            '<p><strong>Nice to have:</strong></p><p>Kubernetes</p><script>x()</script>')
    text = html_to_text(html)
    assert 'x()' not in text
    assert '- 5 years Python' in text
    sections = html_to_sections(html)
    assert [s['heading'] for s in sections] == ['Overview', 'Requirements', 'Nice to have']
    assert 'SQL' in sections[1]['text']


def test_unescape_greenhouse_html():
    assert unescape_html('&lt;p&gt;Hi&lt;/p&gt;') == '<p>Hi</p>'
    assert unescape_html('<p>a &amp; b</p>') == '<p>a &amp; b</p>'


def test_looks_english():
    en = 'We are looking for an engineer to join our team and you will work with the product and design teams. ' * 3
    fr = "Nous recherchons un ingénieur pour rejoindre notre équipe et travailler avec les équipes de la conception. " * 3
    assert looks_english(en)
    assert not looks_english(fr)


@pytest.mark.parametrize('title,expected', [
    ('Software Engineer', 'Mid'),
    ('Senior Software Engineer', 'Senior'),
    ('Sr. Data Scientist', 'Senior'),
    ('Staff Engineer, Infrastructure', 'Lead'),
    ('Engineering Manager, Payments', 'Lead'),
    ('Product Manager', 'Mid'),
    ('Software Engineer Intern', 'Junior'),
    ('New Grad Software Engineer', 'Junior'),
    ('Software Engineer II', 'Mid'),
    ('Head of Sales', 'Lead'),
])
def test_infer_seniority(title, expected):
    assert infer_seniority(title) == expected


def test_workplace_type():
    assert normalize_workplace_type('OnSite') == 'onsite'
    assert normalize_workplace_type('on-site') == 'onsite'
    assert normalize_workplace_type(None, location_text='Remote - US') == 'remote'
    assert normalize_workplace_type(None, is_remote=True) == 'remote'
    assert normalize_workplace_type(None, location_text='Paris') == 'unknown'


def test_extract_skills_aliases_and_ambiguity():
    text = ('Experience with Golang, k8s, Postgres and PyTorch. You will rust-proof our process and '
            'be swift to excel. Knowledge of Go and Rust is a plus. CI/CD via GitHub Actions.')
    skills = extract_skills(text)
    assert {'Go', 'Kubernetes', 'PostgreSQL', 'PyTorch', 'Rust', 'CI/CD'} <= set(skills)
    assert 'Swift' not in skills and 'Excel' not in skills


def test_extract_skills_avoids_r_and_c_false_positives():
    skills = extract_skills('Our R&D team works with C-level execs. Programming in R or C is required.')
    assert 'R' in skills and 'C' in skills
    assert extract_skills('Our R&D team works with C-level execs.') == []


def test_generic_words_are_not_skills():
    text = 'Join our networking events. Keep documentation up to date. Build distributed systems.'
    skills = extract_skills(text)
    assert 'Networking' not in skills and 'Technical Writing' not in skills
    assert 'Distributed Systems' in skills and 'Microservices' not in skills


def test_normalize_skill():
    assert normalize_skill('k8s') == 'Kubernetes'
    assert normalize_skill('postgres') == 'PostgreSQL'
    assert normalize_skill('Underwater basket weaving') == 'Underwater basket weaving'
