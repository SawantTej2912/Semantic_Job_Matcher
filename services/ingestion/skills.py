"""
Curated skill lexicon: canonical skill name -> aliases.

Aliases are matched case-insensitively on word boundaries unless listed in
CASE_SENSITIVE (short/ambiguous tokens such as "Go" or "R"). This is the seed for
skill normalization; extend it rather than adding ad-hoc string matching elsewhere.
"""
import re
from functools import lru_cache
from typing import Dict, List, Pattern, Tuple

SKILLS: Dict[str, List[str]] = {
    # Languages
    'Python': ['python'],
    'Java': ['java'],
    'JavaScript': ['javascript', 'ecmascript'],
    'TypeScript': ['typescript'],
    'Go': ['golang'],
    'Rust': ['rust'],
    'C++': ['c\\+\\+', 'cpp'],
    'C#': ['c#', 'c-sharp'],
    'C': [],
    'Ruby': ['ruby'],
    'PHP': ['php'],
    'Kotlin': ['kotlin'],
    'Swift': ['swift'],
    'Scala': ['scala'],
    'R': [],
    'SQL': ['sql'],
    'Bash': ['bash', 'shell scripting'],
    'Elixir': ['elixir'],
    'Haskell': ['haskell'],
    'MATLAB': ['matlab'],
    'Solidity': ['solidity'],
    # Web / frontend
    'React': ['react', 'react\\.js', 'reactjs'],
    'React Native': ['react native'],
    'Next.js': ['next\\.js', 'nextjs'],
    'Vue.js': ['vue', 'vue\\.js', 'vuejs'],
    'Angular': ['angular'],
    'Svelte': ['svelte'],
    'Node.js': ['node\\.js', 'nodejs', 'node'],
    'HTML': ['html', 'html5'],
    'CSS': ['css', 'css3', 'tailwind', 'sass'],
    'GraphQL': ['graphql'],
    'REST APIs': ['rest', 'restful', 'rest api', 'rest apis'],
    'gRPC': ['grpc'],
    # Backend frameworks
    'Django': ['django'],
    'Flask': ['flask'],
    'FastAPI': ['fastapi'],
    'Spring': ['spring', 'spring boot'],
    'Ruby on Rails': ['rails', 'ruby on rails'],
    '.NET': ['\\.net', 'dotnet', 'asp\\.net'],
    'Express': ['express\\.js', 'expressjs'],
    # Data stores
    'PostgreSQL': ['postgresql', 'postgres'],
    'MySQL': ['mysql'],
    'MongoDB': ['mongodb', 'mongo'],
    'Redis': ['redis'],
    'Elasticsearch': ['elasticsearch', 'opensearch'],
    'Cassandra': ['cassandra'],
    'DynamoDB': ['dynamodb'],
    'Snowflake': ['snowflake'],
    'BigQuery': ['bigquery'],
    'Redshift': ['redshift'],
    'ClickHouse': ['clickhouse'],
    'SQLite': ['sqlite'],
    'Vector Databases': ['vector database', 'vector databases', 'pgvector', 'pinecone', 'weaviate', 'milvus', 'qdrant'],
    # Data engineering
    'Apache Spark': ['spark', 'pyspark', 'apache spark'],
    'Apache Kafka': ['kafka', 'apache kafka'],
    'Apache Airflow': ['airflow'],
    'dbt': ['dbt'],
    'Apache Flink': ['flink'],
    'Hadoop': ['hadoop', 'hive'],
    'ETL': ['etl', 'elt', 'data pipelines'],
    'Databricks': ['databricks'],
    # Cloud / infra
    'AWS': ['aws', 'amazon web services', 'ec2', 's3', 'lambda'],
    'GCP': ['gcp', 'google cloud', 'google cloud platform'],
    'Azure': ['azure'],
    'Docker': ['docker', 'containers'],
    'Kubernetes': ['kubernetes', 'k8s', 'eks', 'gke', 'aks'],
    'Terraform': ['terraform'],
    'Ansible': ['ansible'],
    'Linux': ['linux', 'unix'],
    'CI/CD': ['ci/cd', 'ci / cd', 'continuous integration', 'continuous delivery', 'continuous deployment',
              'github actions', 'jenkins', 'circleci', 'gitlab ci'],
    'Git': ['git', 'github', 'gitlab'],
    'Prometheus': ['prometheus'],
    'Grafana': ['grafana'],
    'Datadog': ['datadog'],
    'Networking': ['tcp/ip', 'bgp', 'network engineering', 'network protocols'],
    'Microservices': ['microservices', 'microservice'],
    'Distributed Systems': ['distributed systems', 'distributed computing'],
    # ML / AI
    'Machine Learning': ['machine learning', 'ml'],
    'Deep Learning': ['deep learning', 'neural networks'],
    'PyTorch': ['pytorch', 'torch'],
    'TensorFlow': ['tensorflow', 'keras'],
    'JAX': ['jax'],
    'scikit-learn': ['scikit-learn', 'sklearn'],
    'NLP': ['nlp', 'natural language processing'],
    'Computer Vision': ['computer vision'],
    'LLMs': ['llm', 'llms', 'large language models', 'large language model', 'generative ai', 'genai'],
    'RAG': ['rag', 'retrieval-augmented generation', 'retrieval augmented generation'],
    'Reinforcement Learning': ['reinforcement learning', 'rlhf'],
    'MLOps': ['mlops', 'model deployment', 'mlflow', 'kubeflow'],
    'CUDA': ['cuda'],
    'Pandas': ['pandas'],
    'NumPy': ['numpy'],
    'Statistics': ['statistics', 'statistical modeling', 'statistical analysis', 'a/b testing', 'experimentation'],
    'Data Analysis': ['data analysis', 'data analytics'],
    'Data Visualization': ['data visualization', 'tableau', 'looker', 'power bi'],
    # Mobile
    'iOS': ['ios'],
    'Android': ['android'],
    'Flutter': ['flutter'],
    # Security
    'Security': ['application security', 'appsec', 'cybersecurity', 'security engineering', 'penetration testing',
                 'threat modeling', 'iam', 'soc 2', 'soc2'],
    'Cryptography': ['cryptography'],
    # Testing
    'Testing': ['unit testing', 'test automation', 'qa automation', 'selenium', 'cypress', 'playwright', 'jest', 'pytest'],
    # Practices / business tools
    'Agile': ['agile', 'scrum', 'kanban'],
    'Product Management': ['product management', 'product roadmap', 'roadmapping'],
    'Project Management': ['project management', 'program management'],
    'Salesforce': ['salesforce'],
    'SAP': ['sap'],
    'Excel': ['excel', 'spreadsheets'],
    'Figma': ['figma'],
    'UX Design': ['ux', 'user experience', 'ux design', 'user research', 'interaction design'],
    'Financial Modeling': ['financial modeling', 'financial modelling'],
    'Accounting': ['accounting', 'gaap', 'ifrs'],
    'SEO': ['seo', 'search engine optimization'],
    'Technical Writing': ['technical writing', 'technical writer', 'api documentation'],
}

# Short or ambiguous names that are also ordinary words: matched case-sensitively only.
CASE_SENSITIVE: Dict[str, List[str]] = {
    'Go': [r'\bGo(?=\s*(?:,|/|\)|and\b|or\b|$))', r'\bGo\s+(?:language|programming)'],
    'R': [r'(?<![\w&/])R(?![\w&/+#\'-])'],
    'C': [r'(?<![\w&/+#.-])C(?![\w&/+#.\'-])'],
    'Rust': [r'\bRust\b'],
    'Swift': [r'\bSwift(?:UI)?\b'],
    'Spring': [r'\bSpring(?: Boot)?\b'],
    'Node.js': [r'\bNode\b'],
    'Agile': [r'\bAgile\b'],
    'Excel': [r'\bExcel\b'],
}
# Aliases that must not be matched case-insensitively (covered by CASE_SENSITIVE instead).
_CASE_SENSITIVE_ONLY_ALIASES = {'rust', 'swift', 'spring', 'spring boot', 'node', 'agile', 'excel'}


@lru_cache(maxsize=1)
def _patterns() -> List[Tuple[str, Pattern]]:
    compiled = []
    for canonical, aliases in SKILLS.items():
        alts = [a for a in aliases if a not in _CASE_SENSITIVE_ONLY_ALIASES]
        if alts:
            compiled.append((canonical, re.compile(r'(?<![\w.+#])(?:' + '|'.join(alts) + r')(?![\w+#])', re.IGNORECASE)))
        for pattern in CASE_SENSITIVE.get(canonical, []):
            compiled.append((canonical, re.compile(pattern)))
    return compiled


def extract_skills(text: str, limit: int = 25) -> List[str]:
    """Return canonical skills mentioned in text, most frequent first."""
    counts: Dict[str, int] = {}
    first_pos: Dict[str, int] = {}
    for canonical, pattern in _patterns():
        matches = list(pattern.finditer(text or ''))
        if matches:
            counts[canonical] = counts.get(canonical, 0) + len(matches)
            first_pos[canonical] = min(first_pos.get(canonical, 10 ** 9), matches[0].start())
    ranked = sorted(counts, key=lambda s: (-counts[s], first_pos[s]))
    return ranked[:limit]


def normalize_skill(name: str) -> str:
    """Map a free-text skill (e.g. from an LLM or resume) to its canonical name when known."""
    for canonical, pattern in _patterns():
        if pattern.fullmatch(name.strip()):
            return canonical
    return name.strip()
