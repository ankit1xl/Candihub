"""Skill normalization.

Two layers:

* Pure functions (``comparison_key``, ``canonical_name``, ``skill_slug``, ``related_skills``)
  driven by the curated alias table below — fully unit tested.
* A small DB helper (``SkillRegistry``) that maps names to ``skills`` rows, creating
  rows for skills that are not in the curated list.

Rules: aliases only map spellings of the *same* technology. Different technologies are
never merged (Java ≠ JavaScript, MySQL ≠ PostgreSQL, Flask ≠ FastAPI). Related
technologies are kept in a separate map; they may be displayed as "related" but they
never satisfy an exact skill requirement.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

# canonical name -> (category, aliases)
CANONICAL_SKILLS: dict[str, tuple[str, list[str]]] = {
    # languages
    "Python": ("language", ["python3", "python 3", "py"]),
    "JavaScript": ("language", ["js", "java script", "ecmascript", "es6", "es2015"]),
    "TypeScript": ("language", ["ts"]),
    "Java": ("language", ["java se", "java ee", "j2ee", "core java"]),
    "C#": ("language", ["c sharp", "csharp"]),
    "C++": ("language", ["cpp", "c plus plus"]),
    "C": ("language", ["c language", "ansi c"]),
    "Go": ("language", ["golang"]),
    "Rust": ("language", []),
    "Ruby": ("language", []),
    "PHP": ("language", []),
    "Kotlin": ("language", []),
    "Swift": ("language", []),
    "Scala": ("language", []),
    "R": ("language", ["r language", "r programming"]),
    "SQL": ("language", ["structured query language"]),
    "Bash": ("language", ["shell scripting", "bash scripting", "shell script"]),
    "PowerShell": ("language", ["power shell"]),
    "HTML": ("language", ["html5"]),
    "CSS": ("language", ["css3"]),
    # frameworks / libraries
    "React": ("framework", ["reactjs", "react.js", "react js"]),
    "React Native": ("framework", ["reactnative"]),
    "Angular": ("framework", ["angularjs", "angular.js", "angular 2+"]),
    "Vue.js": ("framework", ["vue", "vuejs", "vue js"]),
    "Next.js": ("framework", ["nextjs", "next js"]),
    "Node.js": ("framework", ["node", "nodejs", "node js"]),
    "Express": ("framework", ["express.js", "expressjs"]),
    "NestJS": ("framework", ["nest.js", "nest js"]),
    "Django": ("framework", ["django rest framework", "drf"]),
    "Flask": ("framework", []),
    "FastAPI": ("framework", ["fast api"]),
    "Spring Boot": ("framework", ["springboot", "spring-boot"]),
    "Spring": ("framework", ["spring framework"]),
    ".NET": ("framework", ["dotnet", "dot net", ".net core", "asp.net", "asp.net core", ".net framework"]),
    "Ruby on Rails": ("framework", ["rails", "ror"]),
    "Laravel": ("framework", []),
    "Tailwind CSS": ("framework", ["tailwind", "tailwindcss"]),
    "Pandas": ("library", []),
    "NumPy": ("library", ["numpy"]),
    "scikit-learn": ("library", ["sklearn", "scikit learn"]),
    "TensorFlow": ("library", ["tensor flow"]),
    "PyTorch": ("library", ["torch"]),
    # data stores
    "PostgreSQL": ("database", ["postgres", "postgre sql", "postgresql database", "psql", "pgsql"]),
    "MySQL": ("database", ["my sql"]),
    "Microsoft SQL Server": ("database", ["sql server", "mssql", "ms sql", "ms sql server", "t-sql", "tsql"]),
    "Oracle Database": ("database", ["oracle db", "oracle"]),
    "SQLite": ("database", []),
    "MongoDB": ("database", ["mongo", "mongo db"]),
    "Redis": ("database", []),
    "Elasticsearch": ("database", ["elastic search", "elk"]),
    "DynamoDB": ("database", ["dynamo db", "amazon dynamodb"]),
    "Cassandra": ("database", ["apache cassandra"]),
    # cloud / devops
    "AWS": ("cloud", ["amazon web services", "amazon aws"]),
    "Microsoft Azure": ("cloud", ["azure", "ms azure"]),
    "Google Cloud Platform": ("cloud", ["gcp", "google cloud"]),
    "Docker": ("devops", ["docker containers", "dockerfile"]),
    "Kubernetes": ("devops", ["k8s", "kube"]),
    "Terraform": ("devops", []),
    "Ansible": ("devops", []),
    "Jenkins": ("devops", []),
    "GitHub Actions": ("devops", ["gh actions"]),
    "GitLab CI": ("devops", ["gitlab ci/cd", "gitlab-ci"]),
    "CI/CD": ("devops", ["ci cd", "cicd", "continuous integration", "continuous delivery", "continuous deployment"]),
    "Git": ("tool", ["git scm"]),
    "Linux": ("tool", ["gnu/linux"]),
    "Apache Kafka": ("tool", ["kafka"]),
    "RabbitMQ": ("tool", ["rabbit mq"]),
    "GraphQL": ("tool", ["graph ql"]),
    "REST API": ("concept", ["rest", "restful", "rest apis", "restful api", "restful apis", "rest api development", "restful services"]),
    "Microservices": ("concept", ["microservice", "micro services", "microservice architecture"]),
    "Machine Learning": ("concept", ["ml"]),
    "Deep Learning": ("concept", ["dl"]),
    "Natural Language Processing": ("concept", ["nlp"]),
    "Data Analysis": ("concept", ["data analytics"]),
    "Agile": ("methodology", ["agile methodology", "agile methodologies"]),
    "Scrum": ("methodology", []),
    # AI / LLM engineering
    "OpenAI API": ("ai", ["openai", "openai sdk", "chatgpt api", "gpt-4", "gpt-4o", "gpt api"]),
    "Claude": ("ai", ["anthropic", "anthropic api", "claude api"]),
    "Gemini": ("ai", ["google gemini", "gemini api"]),
    "Hugging Face": ("ai", ["huggingface", "hugging face transformers", "hf transformers"]),
    "LangChain": ("ai", ["lang chain"]),
    "LangGraph": ("ai", ["lang graph"]),
    "LlamaIndex": ("ai", ["llama index", "llama-index", "gpt index"]),
    "RAG": ("ai", ["retrieval-augmented generation", "retrieval augmented generation"]),
    "Model Context Protocol": ("ai", ["mcp"]),
    "LLM fine-tuning": ("ai", ["fine-tuning", "fine tuning", "finetuning", "lora", "qlora", "peft"]),
    "Prompt engineering": ("ai", ["prompt design"]),
    "Pinecone": ("database", []),
    "Qdrant": ("database", []),
    "ChromaDB": ("database", ["chroma", "chroma db"]),
    "pgvector": ("database", ["pg vector", "supabase pgvector"]),
    "Weaviate": ("database", []),
    "FAISS": ("database", []),
    "n8n": ("tool", []),
    "Zapier": ("tool", []),
    "UiPath": ("tool", ["ui path"]),
    "Webhooks": ("concept", ["webhook"]),
    "GitHub": ("tool", ["git hub"]),
    "Computer Vision": ("concept", ["cv models"]),
    "OpenCV": ("library", ["open cv"]),
    "spaCy": ("library", ["spacy"]),
    "Streamlit": ("library", []),
    "XGBoost": ("library", []),
    "YOLO": ("library", ["yolov5", "yolov8", "yolo v8"]),
    # business tools
    "Microsoft Excel": ("tool", ["ms excel", "excel", "advanced excel"]),
    "Microsoft Word": ("tool", ["ms word"]),
    "Microsoft PowerPoint": ("tool", ["ms powerpoint", "powerpoint"]),
    "Power BI": ("tool", ["powerbi", "microsoft power bi"]),
    "Tableau": ("tool", []),
    "Jira": ("tool", ["atlassian jira"]),
    "Salesforce": ("tool", ["sfdc"]),
    "SAP": ("tool", []),
    "Figma": ("tool", []),
}

# Related (transferable) technologies. Symmetric. Never used to satisfy a requirement.
RELATED_GROUPS: list[set[str]] = [
    {"Flask", "FastAPI", "Django"},
    {"PostgreSQL", "MySQL", "Microsoft SQL Server", "Oracle Database", "SQLite"},
    {"MongoDB", "DynamoDB", "Cassandra"},
    {"AWS", "Microsoft Azure", "Google Cloud Platform"},
    {"React", "Angular", "Vue.js"},
    {"JavaScript", "TypeScript"},
    {"Docker", "Kubernetes"},
    {"Jenkins", "GitHub Actions", "GitLab CI", "CI/CD"},
    {"Spring Boot", "Spring"},
    {"Express", "NestJS", "Node.js"},
    {"TensorFlow", "PyTorch"},
    {"Power BI", "Tableau"},
    {"OpenAI API", "Claude", "Gemini"},
    {"LangChain", "LangGraph", "LlamaIndex"},
    {"Pinecone", "Qdrant", "ChromaDB", "pgvector", "Weaviate", "FAISS"},
    {"n8n", "Zapier", "UiPath"},
    {"Apache Kafka", "RabbitMQ"},
    {"Terraform", "Ansible"},
]

_WS = re.compile(r"\s+")


def comparison_key(name: str) -> str:
    """Lower-case comparison key. Keeps characters that distinguish technologies (+ # .)."""
    s = unicodedata.normalize("NFKC", name or "").strip().lower()
    s = s.replace("’", "'")
    s = re.sub(r"\((.*?)\)", " ", s)  # drop parentheticals: "Python (advanced)" -> "python"
    s = re.sub(r"[^\w+#./\- ]", " ", s)
    s = _WS.sub(" ", s).strip(" -/.")
    return s


def _compact(key: str) -> str:
    return key.replace(" ", "").replace("-", "").replace("_", "")


def _build_alias_map() -> dict[str, str]:
    m: dict[str, str] = {}
    for canonical, (_cat, aliases) in CANONICAL_SKILLS.items():
        for variant in [canonical, *aliases]:
            k = comparison_key(variant)
            m[k] = canonical
            m[_compact(k)] = canonical
    return m


ALIAS_MAP = _build_alias_map()
_RELATED: dict[str, set[str]] = {}
for _group in RELATED_GROUPS:
    for _s in _group:
        _RELATED.setdefault(_s, set()).update(_group - {_s})


def canonical_name(raw: str) -> str | None:
    """Return the canonical skill name, or a cleaned version of the input if unknown.

    Returns None for empty / junk input.
    """
    key = comparison_key(raw)
    if not key or len(key) > 80:
        return None
    if key in ALIAS_MAP:
        return ALIAS_MAP[key]
    compact = _compact(key)
    if compact in ALIAS_MAP:
        return ALIAS_MAP[compact]
    # Unknown skill: keep the original casing, tidied.
    cleaned = _WS.sub(" ", re.sub(r"\((.*?)\)", " ", unicodedata.normalize("NFKC", raw))).strip(" -/.,;:")
    return cleaned or None


def skill_category(canonical: str) -> str | None:
    entry = CANONICAL_SKILLS.get(canonical)
    return entry[0] if entry else None


def skill_slug(canonical: str) -> str:
    """Alphanumeric lexeme for full-text search (C++ -> cpp, C# -> csharp, .NET -> dotnet)."""
    s = canonical.lower()
    s = s.replace("c++", "cpp").replace("c#", "csharp").replace("f#", "fsharp")
    s = s.replace("+", "plus").replace("#", "sharp")
    if s.startswith("."):
        s = "dot" + s[1:]
    s = s.replace(".", "dot")
    s = re.sub(r"[^a-z0-9]", "", s)
    return s or "x"


def related_skills(canonical: str) -> set[str]:
    return set(_RELATED.get(canonical, set()))


def all_variants(canonical: str) -> list[str]:
    """All spellings that should be treated as the same skill (for evidence searching)."""
    entry = CANONICAL_SKILLS.get(canonical)
    variants = {canonical}
    if entry:
        variants.update(entry[1])
    return sorted(variants, key=len, reverse=True)


def mentioned_in(text_lower: str, canonical: str, raw: str | None = None) -> bool:
    """Is any spelling of the skill present in the (lower-cased) text? Word-boundary aware."""
    candidates = set(all_variants(canonical))
    if raw:
        candidates.add(raw)
    for v in candidates:
        v = v.lower().strip()
        if not v:
            continue
        if len(v) <= 2 or re.search(r"[+#.]", v):
            # Short / symbol-bearing names need explicit boundaries ("C", "R", "C++", ".NET").
            pattern = r"(?<![\w+#.])" + re.escape(v) + r"(?![\w+#])"
        else:
            pattern = r"\b" + re.escape(v) + r"\b"
        if re.search(pattern, text_lower):
            return True
    return False


class SkillRegistry:
    """Resolves names to ``skills`` rows within a session, creating rows on demand."""

    def __init__(self, db: Session):
        self.db = db
        self._cache: dict[str, int] = {}

    def resolve(self, raw: str) -> tuple[int, str] | None:
        from app.models import Skill, SkillAlias

        canonical = canonical_name(raw)
        if not canonical:
            return None
        key = comparison_key(canonical)
        if key in self._cache:
            return self._cache[key], canonical

        alias_key = comparison_key(raw)
        alias = self.db.get(SkillAlias, alias_key)
        if alias is not None:
            skill = self.db.get(Skill, alias.skill_id)
            if skill is not None:
                self._cache[key] = skill.id
                return skill.id, skill.name

        stmt = (
            insert(Skill)
            .values(name=canonical, normalized_key=key, slug=skill_slug(canonical), category=skill_category(canonical))
            .on_conflict_do_nothing(index_elements=["normalized_key"])
        )
        self.db.execute(stmt)
        skill = self.db.execute(select(Skill).where(Skill.normalized_key == key)).scalar_one()
        self._cache[key] = skill.id
        return skill.id, skill.name

    def lookup_ids(self, canonical_names: list[str]) -> dict[str, int]:
        """Existing skill ids for canonical names (does not create)."""
        from app.models import Skill

        keys = {comparison_key(n): n for n in canonical_names}
        if not keys:
            return {}
        rows = self.db.execute(select(Skill.id, Skill.normalized_key).where(Skill.normalized_key.in_(list(keys)))).all()
        return {keys[k]: sid for sid, k in rows}
