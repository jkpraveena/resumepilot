import re
import logging
from typing import Any, Dict, List

logger = logging.getLogger("DeterministicAnalysis")

# Curated list of common technical skills for python skills extraction
TECH_SKILLS_DATABASE = [
    "python", "java", "javascript", "typescript", "c++", "c#", "ruby", "go", "rust", "php",
    "html", "css", "react", "angular", "vue", "node", "express", "fastapi", "django", "flask",
    "spring", "hibernate", "sql", "mysql", "postgresql", "mongodb", "redis", "cassandra",
    "git", "docker", "kubernetes", "jenkins", "terraform", "ansible", "aws", "gcp", "azure",
    "linux", "bash", "graphql", "rest api", "microservices", "ci/cd", "agile", "scrum",
    "machine learning", "data science", "pytorch", "tensorflow", "pandas", "numpy", "scikit-learn",
    "spark", "hadoop", "kafka", "rabbitmq", "maven", "gradle", "pytest", "jira", "confluence"
]

def validate_file_content(text: str) -> None:
    """Validates that parsed text is not empty."""
    if not text or not text.strip():
        raise ValueError("Resume text is empty. Please upload a valid text-based PDF.")

def extract_contact_info(text: str) -> Dict[str, str]:
    """Detects and extracts email and phone numbers."""
    email_pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
    phone_pattern = r'\b(?:\+?\d{1,3}[-.●\s]?)?\(?\d{3}\)?[-.●\s]?\d{3}[-.●\s]?\d{4}\b'
    
    email_match = re.search(email_pattern, text)
    phone_match = re.search(phone_pattern, text)
    
    return {
        "email": email_match.group(0) if email_match else "Not found",
        "phone": phone_match.group(0) if phone_match else "Not found"
    }

def detect_sections(text: str) -> Dict[str, str]:
    """Detects and partitions common sections of the resume text."""
    headers = {
        "education": ["education", "academic background", "credentials", "qualifications", "academic profile"],
        "experience": ["experience", "employment history", "work history", "professional experience", "professional history", "career history"],
        "skills": ["skills", "technical skills", "languages and tools", "core competencies", "technologies", "expertise"],
        "projects": ["projects", "personal projects", "academic projects", "key projects", "notable projects"]
    }
    
    lines = text.split("\n")
    sections = {"education": "", "experience": "", "skills": "", "projects": ""}
    current_section = None
    
    for line in lines:
        clean_line = line.strip().lower()
        if not clean_line:
            continue
            
        # Check if line is a section header
        found_header = False
        for sec_name, keywords in headers.items():
            for kw in keywords:
                if re.match(rf"^[^a-zA-Z]*{kw}[^a-zA-Z]*$", clean_line):
                    current_section = sec_name
                    found_header = True
                    break
            if found_header:
                break
        
        if not found_header and current_section:
            sections[current_section] += line + "\n"
            
    # Clean up trailing newlines
    for key in sections:
        sections[key] = sections[key].strip()
        
    return sections

def detect_missing_sections(sections: Dict[str, str]) -> List[str]:
    """Detects which standard resume sections are missing."""
    missing = []
    for section_name, content in sections.items():
        if not content or len(content.strip()) < 10:
            missing.append(section_name.capitalize())
    return missing

def extract_skills(text: str) -> List[str]:
    """Extracts technical skills present in the resume based on a skills database."""
    found_skills = []
    lower_text = text.lower()
    for skill in TECH_SKILLS_DATABASE:
        # Match using word boundaries to avoid matching sub-words (e.g. 'go' inside 'good')
        pattern = rf"\b{re.escape(skill)}\b"
        if re.search(pattern, lower_text):
            found_skills.append(skill.title() if len(skill) > 2 else skill.upper())
    return sorted(list(set(found_skills)))

def calculate_stats(text: str) -> Dict[str, Any]:
    """Calculates basic character and word counts."""
    words = text.split()
    word_count = len(words)
    char_count = len(text)
    read_time_seconds = max(1, int((word_count / 200) * 60))
    
    return {
        "word_count": word_count,
        "character_count": char_count,
        "estimated_read_time_seconds": read_time_seconds
    }

def count_ats_keywords(resume_text: str, job_description: str) -> Dict[str, Any]:
    """Performs a deterministic basic keyword match against job description."""
    if not job_description or not job_description.strip():
        return {
            "score": 0,
            "matched_keywords": [],
            "missing_keywords": []
        }
        
    # Extract words
    resume_words = set(re.findall(r"\b[a-zA-Z]{3,}\b", resume_text.lower()))
    job_words = set(re.findall(r"\b[a-zA-Z]{3,}\b", job_description.lower()))
    
    # Common stopwords to exclude from keyword match
    stop_words = {
        "and", "the", "for", "with", "this", "that", "from", "your", "they", "will", 
        "have", "been", "work", "team", "year", "role", "highly", "must", "required", 
        "looking", "should", "their", "about", "other", "under", "using", "through",
        "development", "systems", "development", "ability", "experience"
    }
    
    job_keywords = {w for w in job_words if w not in stop_words}
    
    matched = list(job_keywords.intersection(resume_words))
    missing = list(job_keywords.difference(resume_words))
    
    # Simple score based on percentage of matching keywords
    score = int((len(matched) / len(job_keywords)) * 100) if job_keywords else 100
    
    return {
        "score": score,
        "matched_keywords": sorted(matched),
        "missing_keywords": sorted(missing)[:15]
    }
