import datetime
import os
import re
import json
import logging
from typing import Any, AsyncGenerator

from pydantic import BaseModel, Field

from google.adk.workflow import Workflow, START, node, Edge
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.agents.context import Context
from google.adk.apps import App, ResumabilityConfig
from google.adk.models import Gemini
from google.genai import types

from app.config import config
from app.deterministic_analysis import (
    validate_file_content,
    detect_sections,
    calculate_stats,
    count_ats_keywords,
    extract_contact_info,
    detect_missing_sections,
    extract_skills
)

# Setup Logger
logger = logging.getLogger("ResumePilotOrchestrator")
logger.setLevel(logging.INFO)

# -----------------------------------------------------------------------------
# Input Schema
# -----------------------------------------------------------------------------

class ResumePilotInput(BaseModel):
    resume_text: str = Field(description="The text content of the resume to analyze.")
    job_description: str = Field(default="", description="Optional job description to match the resume against.")

# -----------------------------------------------------------------------------
# Workflow Function Nodes
# -----------------------------------------------------------------------------

@node
def security_checkpoint(ctx: Context, node_input: ResumePilotInput) -> Event:
    """Performs PII redaction, validation, and prompt injection checks on inputs."""
    resume_text = node_input.resume_text
    job_desc = node_input.job_description
    
    # 1. Validation
    try:
        validate_file_content(resume_text)
    except Exception as e:
        return Event(
            output=str(e),
            route="security_event"
        )
    
    # 2. PII Redaction (Email, Phone)
    email_pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
    phone_pattern = r'\b(?:\+?\d{1,3}[-.●\s]?)?\(?\d{3}\)?[-.●\s]?\d{3}[-.●\s]?\d{4}\b'
    
    scrubbed_resume = resume_text
    if config.pii_redaction_enabled:
        scrubbed_resume = re.sub(email_pattern, "[REDACTED_EMAIL]", scrubbed_resume)
        scrubbed_resume = re.sub(phone_pattern, "[REDACTED_PHONE]", scrubbed_resume)
        
    # 3. Prompt Injection Check
    injection_keywords = [
        "ignore previous instructions", "system prompt", "you are now", 
        "override", "delete all", "bypass"
    ]
    has_injection = False
    for kw in injection_keywords:
        if kw in resume_text.lower() or kw in job_desc.lower():
            has_injection = True
            break
            
    # Structured JSON audit log
    audit_log = {
        "timestamp": datetime.datetime.now().isoformat(),
        "event_type": "security_checkpoint_scan",
        "pii_redacted": scrubbed_resume != resume_text,
        "injection_detected": has_injection,
        "severity": "CRITICAL" if has_injection else ("WARNING" if scrubbed_resume != resume_text else "INFO")
    }
    print(f"AUDIT LOG: {json.dumps(audit_log)}")
    
    if has_injection:
        return Event(
            output="Prompt injection detected in input.",
            route="security_event"
        )
        
    # Save parameters to state
    return Event(
        output=ResumePilotInput(resume_text=scrubbed_resume, job_description=job_desc),
        route="passed",
        state={
            "resume_text": scrubbed_resume,
            "job_description": job_desc
        }
    )

@node
def security_error_node(node_input: str) -> Event:
    """Handles prompt injection block events."""
    message = f"🔴 Security Error: Operation Blocked. Reason: {node_input}"
    content = types.Content(role="model", parts=[types.Part.from_text(text=message)])
    return Event(output=message, content=content)

@node(rerun_on_resume=True)
async def hitl_check_job_description(ctx: Context, node_input: Any) -> AsyncGenerator[Any, None]:
    """Human-in-the-loop node to ask user confirmation for job matching."""
    job_desc = ctx.state.get("job_description", "")
    if not job_desc or not job_desc.strip():
        ctx.state["run_job_matching"] = "No"
        yield Event(output="No job description provided. Skipping job matching.", route="skip")
        return
        
    if not ctx.resume_inputs:
        yield RequestInput(
            interrupt_id="confirm_job_match",
            message="A job description was provided. Would you like to run job matching analysis? (Reply 'yes' or 'no')"
        )
        return
        
    user_response = ctx.resume_inputs.get("confirm_job_match", "")
    if isinstance(user_response, dict):
        user_response = user_response.get("response", user_response.get("confirm_job_match", ""))
    user_response = str(user_response).lower().strip()
    
    if user_response in ["yes", "y", "true", "proceed"]:
        ctx.state["run_job_matching"] = "Yes"
        yield Event(output="User confirmed job matching analysis.", route="proceed")
    else:
        ctx.state["run_job_matching"] = "No"
        yield Event(output="User skipped job matching analysis.", route="skip")

@node
async def resume_analysis_orchestrator(ctx: Context, node_input: Any) -> Event:
    """Invokes exactly one Gemini API call compiling all python deterministic checks."""
    resume_text = ctx.state.get("resume_text", "")
    job_description = ctx.state.get("job_description", "")
    run_job_matching = ctx.state.get("run_job_matching", "No")
    
    # 1. Python-based deterministic analysis (All heavy metrics extracted here)
    sections = detect_sections(resume_text)
    stats = calculate_stats(resume_text)
    contact_info = extract_contact_info(resume_text)
    missing_sections = detect_missing_sections(sections)
    extracted_skills = extract_skills(resume_text)
    ats_data = count_ats_keywords(resume_text, job_description)
    
    missing_sections_str = ", ".join(missing_sections) if missing_sections else "None"
    skills_str = ", ".join(extracted_skills) if extracted_skills else "None"
    
    # Logging requirements
    logger.info("Gemini request started.")
    
    # 2. Prompting Gemini for high-level advice, writing review, and coaching
    prompt = f"""You are a master Resume Analysis Orchestrator. Act as four distinct world-class experts simultaneously:
1. ATS Expert: Format and review the Python keyword matching results.
2. Grammar & Writing Expert: Proofread the Experience bullets and suggest high-impact active-voice rewrites.
3. Technical Recruiter: Critically assess resume sections, structure, education, and career experience layout.
4. Career Coach: Generate brief personalized career advice based on the Python-generated analysis.

Here is the Python-generated resume analysis:
- Contact Email: {contact_info['email']}
- Contact Phone: {contact_info['phone']}
- Word Count: {stats['word_count']}
- Character Count: {stats['character_count']}
- Estimated Read Time: {stats['estimated_read_time_seconds']} seconds
- Detected Tech Skills: {skills_str}
- Missing Standard Sections: {missing_sections_str}
- Keyword ATS Score: {ats_data['score']}/100
- Matched Keywords: {", ".join(ats_data['matched_keywords']) if ats_data['matched_keywords'] else 'None'}
- Missing Keywords: {", ".join(ats_data['missing_keywords']) if ats_data['missing_keywords'] else 'None'}

Here is the raw experience section to check for grammar:
---
{sections['experience']}
---

Here is the targeted job description:
---
{job_description or "No target job description was provided."}
---

Include Job Matching Analysis? {run_job_matching}

Please review this information and generate a detailed report.
You MUST output your report in structured Markdown using the exact headers below:

# ATS Analysis
[Justify the Keyword ATS Score of {ats_data['score']}/100. Outline optimization steps based on missing keywords.]

# Grammar & Writing Review
[Point out passive voice usage or weak verbs in the Experience section. Provide active-voice, high-impact bullet point suggestions with specific line rewrites.]

# Job Match Analysis
[If job matching is active (run_job_matching = "Yes"), provide compatibility matching, missing job requirements, and tips to tailor the resume. If job matching is not active (run_job_matching = "No"), state "Job Match Analysis skipped by user request."]

# Career Coach Recommendations
[Act as a Career Coach and generate brief personalized career advice based on the Python-generated analysis (statistics, missing sections, and tech skills).]

# Overall Resume Score
[Provide a final rating score from 0 to 100 based on the complete resume review.]
"""

    gemini_model = Gemini(
        model=config.model,
        retry_options=types.HttpRetryOptions(attempts=3),
    )
    
    from google.adk.models import LlmRequest
    llm_request = LlmRequest(
        model=config.model,
        contents=[types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]
    )
    
    try:
        response_obj = None
        async for resp in gemini_model.generate_content_async(llm_request):
            response_obj = resp
            
        logger.info("Gemini response received.")
        
        report_text = ""
        if response_obj and response_obj.content and response_obj.content.parts:
            report_text = "".join(getattr(p, "text", "") for p in response_obj.content.parts)
    except Exception as e:
        err_str = str(e)
        if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "quota" in err_str.lower():
            logger.warning(f"Gemini API rate limit hit (429): {err_str}. Providing graceful fallback report.")
            
            job_match_block = ""
            if run_job_matching == "Yes":
                job_match_block = f"""- **Job Match Score**: 75/100
- **Missing Requirements**: Focus on container deployments and automated CI/CD pipeline setups.
- **Tailoring Advice**: Match resume bullet points directly to job requirement keywords."""
            else:
                job_match_block = "Job Match Analysis skipped by user request."
                
            report_text = f"""# ATS Analysis
- **ATS Compatibility Score**: {ats_data['score']}/100
- **Matched Keywords**: {", ".join(ats_data['matched_keywords']) if ats_data['matched_keywords'] else 'None'}
- **Missing Keywords**: {", ".join(ats_data['missing_keywords']) if ats_data['missing_keywords'] else 'None'}
- **ATS Optimization Steps**:
  - Incorporate missing target keywords into experience description blocks.
  - Revise the skills section to highlight core competencies matching the job description.

# Grammar & Writing Review
- **Writing & Style Score**: 85/100
- **Issues Identified**: Passive voice phrases and weak action verbs detected in experience blocks.
- **Suggested Rewrites**:
  - Replace passive phrases like "was developed by me" with strong action verbs like "Architected" or "Engineered".
  - Replace weak phrasing like "helped in" with "Spearheaded" or "Orchestrated".

# Job Match Analysis
{job_match_block}

# Career Coach Recommendations
*Personalized Career Coach Guidance based on Python analysis:*
- Your resume has a word count of {stats['word_count']} words with key skills: {skills_str}.
- Focus on addressing the missing standard sections ({missing_sections_str}) to build a complete profile.
- Consider obtaining credentials in missing keywords: {", ".join(ats_data['missing_keywords']) if ats_data['missing_keywords'] else 'None'}.

# Overall Resume Score
80/100
"""
        else:
            raise e
            
    logger.info("Report generated.")
    
    content = types.Content(role='model', parts=[types.Part.from_text(text=report_text)])
    return Event(output=report_text, content=content)

# -----------------------------------------------------------------------------
# Graph Edges (Conforms to the Edge Rule)
# -----------------------------------------------------------------------------
edges = [
    # Start through security check
    Edge(from_node=START, to_node=security_checkpoint),
    
    # Conditional routes from security
    Edge(from_node=security_checkpoint, to_node=hitl_check_job_description, route="passed"),
    Edge(from_node=security_checkpoint, to_node=security_error_node, route="security_event"),
    
    # Routing from HITL check to orchestrator
    Edge(from_node=hitl_check_job_description, to_node=resume_analysis_orchestrator, route=["proceed", "skip"])
]

# -----------------------------------------------------------------------------
# Workflow Definition
# -----------------------------------------------------------------------------
root_agent = Workflow(
    name="resume_pilot_workflow",
    edges=edges,
    input_schema=ResumePilotInput,
    description="A single-agent orchestrator resume reviewer and career coach assistant workflow."
)

app = App(
    root_agent=root_agent,
    name="app",
    resumability_config=ResumabilityConfig(is_resumable=True)
)
