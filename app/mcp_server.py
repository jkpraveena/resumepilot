import sys
from mcp.server.fastmcp import FastMCP

# Initialize FastMCP Server
mcp = FastMCP("ResumePilotTools")

@mcp.tool()
def extract_resume_keywords(text: str) -> list[str]:
    """Extract standard technology and business keywords from a resume block.
    
    Args:
        text: The text block to analyze.
    """
    keywords = [
        "python", "java", "javascript", "typescript", "c++", "rust", "go",
        "react", "angular", "vue", "node", "django", "flask", "fastapi",
        "docker", "kubernetes", "sql", "nosql", "postgresql", "mongodb",
        "aws", "gcp", "azure", "machine learning", "data science", "nlp",
        "agile", "scrum", "git", "ci/cd", "rest api", "graphql", "terraform",
        "project management", "system design", "microservices"
    ]
    found = [kw for kw in keywords if kw in text.lower()]
    return found

@mcp.tool()
def calculate_ats_score(resume_keywords: list[str], job_keywords: list[str]) -> dict:
    """Compare resume keywords with job description keywords to calculate compatibility score.
    
    Args:
        resume_keywords: List of keywords found in the resume.
        job_keywords: List of keywords required in the job description.
    """
    if not job_keywords:
        return {
            "score": 50,
            "match_percentage": 50,
            "matched": [],
            "missing": []
        }
    
    resume_set = set(k.lower() for k in resume_keywords)
    job_set = set(k.lower() for k in job_keywords)
    
    matched = resume_set.intersection(job_set)
    missing = list(job_set - resume_set)
    
    score = int((len(matched) / len(job_set)) * 100) if job_set else 0
    return {
        "score": score,
        "match_percentage": score,
        "matched": list(matched),
        "missing": missing
    }

@mcp.tool()
def check_grammar_style(text: str) -> dict:
    """Analyze text for readability, passive voice, and weak action verbs.
    
    Args:
        text: The text content to analyze.
    """
    passive_indicators = ["was developed by", "was managed by", "was written by", "responsible for", "helped in"]
    weak_verbs = ["used", "utilized", "assisted", "did", "worked", "helped", "made"]
    
    found_passive = [ind for ind in passive_indicators if ind in text.lower()]
    found_weak = [verb for verb in weak_verbs if verb in text.lower().split()]
    
    deductions = len(found_passive) * 10 + len(found_weak) * 5
    score = max(30, 100 - deductions)
    
    return {
        "grammar_style_score": score,
        "passive_voice_instances": found_passive,
        "weak_verbs_found": found_weak,
        "suggestions": [
            "Use active voice instead of passive (e.g. 'Led team' instead of 'Team was led by').",
            "Use strong action verbs like 'Architected', 'Spearheaded', 'Optimized'."
        ]
    }

if __name__ == "__main__":
    mcp.run()
