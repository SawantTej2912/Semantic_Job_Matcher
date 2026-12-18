"""
Synthetic persona plan and resume generation for the evaluation set.

The plan is deterministic (seeded). Each persona is turned into a plain-text resume by
services.llm.complete(task='eval_generate'). Personas are NOT derived from any single posting
(that would make retrieval evaluation circular); they are drawn from role families that occur in
the eval_v1 corpus. Everything here is fake: names come from a fixed list, emails use example.com.
"""
import random
import re
from typing import Dict, List

# family -> (weight, titles by seniority stem, skill pool, domains)
FAMILIES: Dict[str, dict] = {
    'backend': {'weight': 9, 'title': 'Backend Software Engineer',
                'skills': ['Python', 'Java', 'Go', 'PostgreSQL', 'REST APIs', 'Kafka', 'Docker', 'Kubernetes', 'AWS', 'Redis', 'gRPC', 'Microservices'],
                'domains': ['payments', 'e-commerce', 'logistics', 'fintech', 'developer tools']},
    'frontend': {'weight': 5, 'title': 'Frontend Engineer',
                 'skills': ['JavaScript', 'TypeScript', 'React', 'Next.js', 'CSS', 'GraphQL', 'Jest', 'Webpack', 'Accessibility', 'Redux'],
                 'domains': ['SaaS dashboards', 'consumer apps', 'design systems', 'media']},
    'fullstack': {'weight': 6, 'title': 'Full Stack Engineer',
                  'skills': ['TypeScript', 'React', 'Node.js', 'PostgreSQL', 'Python', 'Django', 'AWS', 'Docker', 'GraphQL', 'REST APIs'],
                  'domains': ['B2B SaaS', 'marketplaces', 'healthtech', 'edtech']},
    'ml': {'weight': 6, 'title': 'Machine Learning Engineer',
           'skills': ['Python', 'PyTorch', 'TensorFlow', 'scikit-learn', 'NLP', 'LLMs', 'MLOps', 'Docker', 'AWS', 'Spark', 'Computer Vision'],
           'domains': ['recommendation systems', 'search ranking', 'fraud detection', 'speech', 'autonomous vehicles']},
    'data_eng': {'weight': 5, 'title': 'Data Engineer',
                 'skills': ['Python', 'SQL', 'Spark', 'Airflow', 'dbt', 'Snowflake', 'Kafka', 'AWS', 'Databricks', 'Terraform'],
                 'domains': ['analytics platforms', 'streaming pipelines', 'data warehousing']},
    'data_science': {'weight': 4, 'title': 'Data Scientist',
                     'skills': ['Python', 'SQL', 'pandas', 'scikit-learn', 'Statistics', 'A/B testing', 'Tableau', 'R', 'Causal inference'],
                     'domains': ['growth analytics', 'marketplace pricing', 'product analytics']},
    'infra_sre': {'weight': 6, 'title': 'Site Reliability Engineer',
                  'skills': ['Kubernetes', 'Terraform', 'AWS', 'Linux', 'Prometheus', 'Grafana', 'Python', 'Go', 'CI/CD', 'Observability'],
                  'domains': ['cloud infrastructure', 'platform engineering', 'incident response']},
    'security': {'weight': 5, 'title': 'Security Engineer',
                 'skills': ['Threat detection', 'SIEM', 'Python', 'Incident response', 'AWS security', 'Penetration testing', 'IAM', 'Vulnerability management', 'SOC2'],
                 'domains': ['detection and response', 'application security', 'cloud security', 'GRC']},
    'mobile': {'weight': 3, 'title': 'Mobile Engineer',
               'skills': ['Swift', 'Kotlin', 'iOS', 'Android', 'React Native', 'Objective-C', 'Jetpack Compose', 'SwiftUI'],
               'domains': ['consumer apps', 'fintech apps', 'ride sharing']},
    'product': {'weight': 5, 'title': 'Product Manager',
                'skills': ['Roadmapping', 'User research', 'SQL', 'A/B testing', 'Stakeholder management', 'Jira', 'Analytics', 'Go-to-market'],
                'domains': ['B2B SaaS', 'payments', 'consumer growth', 'developer platforms']},
    'design': {'weight': 3, 'title': 'Product Designer',
               'skills': ['Figma', 'User research', 'Prototyping', 'Design systems', 'Interaction design', 'Usability testing'],
               'domains': ['SaaS', 'consumer apps', 'enterprise tools']},
    'sales_ae': {'weight': 7, 'title': 'Account Executive',
                 'skills': ['Salesforce', 'Enterprise sales', 'Pipeline management', 'Negotiation', 'MEDDIC', 'Outbound prospecting', 'Forecasting'],
                 'domains': ['enterprise SaaS', 'cybersecurity', 'cloud infrastructure', 'fintech']},
    'solutions': {'weight': 4, 'title': 'Solutions Engineer',
                  'skills': ['Technical demos', 'Python', 'APIs', 'Pre-sales', 'Salesforce', 'Cloud architecture', 'Proof of concept'],
                  'domains': ['data platforms', 'security', 'developer tools']},
    'customer_success': {'weight': 3, 'title': 'Customer Success Manager',
                         'skills': ['Account management', 'Renewals', 'Onboarding', 'Salesforce', 'Gainsight', 'QBRs', 'Churn analysis'],
                         'domains': ['B2B SaaS', 'fintech', 'HR tech']},
    'marketing': {'weight': 4, 'title': 'Marketing Manager',
                  'skills': ['Demand generation', 'SEO', 'HubSpot', 'Content strategy', 'Paid media', 'Analytics', 'Campaign management', 'Product marketing'],
                  'domains': ['B2B SaaS', 'consumer brands', 'events']},
    'recruiting': {'weight': 3, 'title': 'Technical Recruiter',
                   'skills': ['Sourcing', 'Greenhouse', 'Candidate experience', 'Interviewing', 'Workday', 'Employer branding', 'Stakeholder management'],
                   'domains': ['engineering hiring', 'high-growth startups', 'university recruiting']},
    'finance': {'weight': 4, 'title': 'Financial Analyst',
                'skills': ['Financial modeling', 'Excel', 'FP&A', 'SQL', 'Forecasting', 'NetSuite', 'Budgeting', 'Variance analysis'],
                'domains': ['SaaS finance', 'strategic finance', 'accounting']},
    'ops': {'weight': 4, 'title': 'Business Operations Manager',
            'skills': ['Process improvement', 'Program management', 'SQL', 'Excel', 'Stakeholder management', 'Vendor management', 'Project planning', 'Analytics'],
            'domains': ['go-to-market ops', 'sales operations', 'supply chain', 'people operations']},
}

SENIORITY_WEIGHTS = [('Junior', 0.12), ('Mid', 0.35), ('Senior', 0.35), ('Lead', 0.18)]
SENIORITY_TITLE_PREFIX = {'Junior': ['Associate', 'Junior', ''], 'Mid': ['', ''], 'Senior': ['Senior'],
                          'Lead': ['Staff', 'Lead', 'Principal']}
SENIORITY_YEARS = {'Junior': (0, 2), 'Mid': (3, 5), 'Senior': (6, 10), 'Lead': (10, 16)}

LOCATIONS = ['San Francisco, CA', 'New York, NY', 'Seattle, WA', 'Austin, TX', 'Boston, MA', 'Chicago, IL',
             'Denver, CO', 'Los Angeles, CA', 'London, UK', 'Dublin, Ireland', 'Toronto, Canada',
             'Berlin, Germany', 'Singapore', 'Bengaluru, India', 'Remote (US)']
WORKPLACE = ['remote', 'hybrid', 'onsite', 'flexible']
DEGREES = ['B.S. Computer Science', 'B.A. Economics', 'M.S. Computer Science', 'B.S. Information Systems',
           'MBA', 'B.S. Mathematics', 'B.A. Business Administration', 'M.S. Data Science', 'B.S. Electrical Engineering']

FIRST = ['Avery', 'Jordan', 'Riley', 'Morgan', 'Casey', 'Taylor', 'Quinn', 'Rowan', 'Sasha', 'Devon', 'Emery',
         'Harper', 'Kai', 'Logan', 'Noor', 'Priya', 'Mateo', 'Lena', 'Omar', 'Mei', 'Tomas', 'Ines', 'Arjun',
         'Chloe', 'Ibrahim', 'Yuki', 'Nadia', 'Felix', 'Amara', 'Diego']
LAST = ['Calder', 'Whitfield', 'Okafor', 'Lindqvist', 'Moreau', 'Tanaka', 'Delgado', 'Brennan', 'Haddad',
        'Novak', 'Castellanos', 'Ibarra', 'Fitzgerald', 'Sandoval', 'Petrov', 'Nakamura', 'Osei', 'Bergstrom',
        'Verma', 'Hollis', 'Marchetti', 'Abbasi', 'Kowalski', 'Reyes', 'Thornton']


def build_plan(n: int = 60, seed: int = 13) -> List[dict]:
    """Deterministic persona plan: families by weight, seniority by corpus-like weights, varied skills/locations."""
    rng = random.Random(seed)
    names = list(FAMILIES)
    weights = [FAMILIES[f]['weight'] for f in names]
    # Largest-remainder allocation of n across families so small n still covers the mix.
    total = sum(weights)
    quota = {f: n * w / total for f, w in zip(names, weights)}
    counts = {f: int(q) for f, q in quota.items()}
    for f in sorted(names, key=lambda f: quota[f] - counts[f], reverse=True)[: n - sum(counts.values())]:
        counts[f] += 1
    slots = [f for f in names for _ in range(counts[f])]
    rng.shuffle(slots)

    plan, used_names = [], set()
    for i, family in enumerate(slots):
        fam = FAMILIES[family]
        seniority = rng.choices([s for s, _ in SENIORITY_WEIGHTS], [w for _, w in SENIORITY_WEIGHTS])[0]
        while True:
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            if name not in used_names:
                used_names.add(name)
                break
        lo, hi = SENIORITY_YEARS[seniority]
        prefix = rng.choice(SENIORITY_TITLE_PREFIX[seniority])
        title = f"{prefix} {fam['title']}".strip()
        skills = rng.sample(fam['skills'], k=min(len(fam['skills']), rng.randint(5, 8)))
        plan.append({
            'query_id': f"q{i + 1:03d}",
            'name': name,
            'email': re.sub(r'[^a-z.]', '', name.lower().replace(' ', '.')) + '@example.com',
            'family': family,
            'seniority': seniority,
            'target_title': title,
            'years_experience': rng.randint(lo, hi),
            'skills': skills,
            'domain': rng.choice(fam['domains']),
            'location': rng.choice(LOCATIONS),
            'workplace_preference': rng.choice(WORKPLACE),
            'education': rng.choice(DEGREES),
        })
    return plan


def generation_prompt(p: dict, variant: int = 0) -> str:
    extra = '' if variant == 0 else '\nBe sure the resume is between 350 and 650 words and has all the sections below.'
    return f"""Write a realistic, plain-text resume for a FICTIONAL job seeker. Output ONLY the resume text, no commentary, no markdown formatting characters.

Candidate facts (use them; invent plausible fictional employers, schools, projects):
- Name: {p['name']}
- Email: {p['email']}
- Location: {p['location']} (prefers {p['workplace_preference']} work)
- Current/target role: {p['target_title']} ({p['seniority']} level, about {p['years_experience']} years of experience)
- Domain focus: {p['domain']}
- Core skills to feature: {', '.join(p['skills'])}
- Education: {p['education']}

Format: header lines (name, email, location), then these sections each on its own line as a heading in Title Case:
Summary, Experience, Projects, Skills, Education.
Experience: 2 to 4 roles in reverse chronological order, each with title, company, dates like "Jan 2021 - Present", and 3 to 4 concrete bullets with technologies and measurable outcomes. Total length 300 to 700 words.
Do not mention that this is fictional. Do not use real companies' confidential details.{extra}"""


_SECTION_RE = {s: re.compile(rf'^\s*{s}\s*:?\s*$', re.I | re.M) for s in ('Summary', 'Experience', 'Skills', 'Education')}


def valid_resume(text: str) -> bool:
    words = len(text.split())
    return 250 <= words <= 800 and all(r.search(text) for r in _SECTION_RE.values())


def generate_resume(p: dict) -> dict:
    """Returns {resume_text, provider, model}; raises LLMUnavailableError when no provider can serve."""
    from services.llm import complete
    last = None
    for variant in (0, 1):
        res = complete(task='eval_generate', prompt=generation_prompt(p, variant), max_tokens=2500, temperature=0.7 if variant == 0 else 0.9)
        text = re.sub(r'^```\w*\s*|\s*```$', '', res.text.strip())
        last = {'resume_text': text, 'provider': res.provider, 'model': res.model}
        if valid_resume(text):
            return last
    raise ValueError(f"{p['query_id']}: generated resume failed validation (words={len(last['resume_text'].split())})")
