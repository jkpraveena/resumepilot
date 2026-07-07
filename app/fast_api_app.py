# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import contextlib
import os
from collections.abc import AsyncIterator

import google.auth
from a2a.server.tasks import InMemoryTaskStore
from dotenv import load_dotenv
from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner
from google.cloud import logging as google_cloud_logging

from app.app_utils import services
from app.app_utils.a2a import attach_a2a_routes
from app.app_utils.reasoning_engine_adapter import (
    attach_reasoning_engine_routes,
)
from app.app_utils.telemetry import (
    setup_agent_engine_telemetry,
    setup_telemetry,
)
from app.app_utils.typing import Feedback

load_dotenv()
setup_telemetry()

class LocalLogger:
    def __init__(self):
        import logging
        self._logger = logging.getLogger("fast_api_app")
    def log_struct(self, data, severity="INFO"):
        import json
        self._logger.info(f"[{severity}] {json.dumps(data)}")
    def info(self, msg):
        self._logger.info(msg)
    def warning(self, msg):
        self._logger.warning(msg)
    def error(self, msg):
        self._logger.error(msg)

try:
    setup_agent_engine_telemetry()
    import google.auth
    _, project_id = google.auth.default()
    logging_client = google_cloud_logging.Client()
    logger = logging_client.logger(__name__)
except Exception:
    logger = LocalLogger()
    logger.info("Google Cloud Credentials not found. Using local fallback logger.")
allow_origins = (
    os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None
)

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Runner for the A2A path, sharing the same session/artifact services as the
    # adk_api and reasoning_engine paths (see services.py). Imported here so the
    # agent is built after env/telemetry setup.
    from app.agent import app as adk_app
    from app.agent import root_agent

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    # Shared by the A2A path and the reasoning_engine adapter routes.
    app.state.runner = runner
    app.state.agent_app_name = adk_app.name
    await attach_a2a_routes(
        app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path=f"/a2a/{adk_app.name}",
    )
    yield


app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=True,
    artifact_service_uri=services.ARTIFACT_SERVICE_URI,
    allow_origins=allow_origins,
    session_service_uri=services.SESSION_SERVICE_URI,
    otel_to_cloud=False,
    lifespan=lifespan,
)
app.title = "resume-pilot"
app.description = "API for interacting with the Agent resume-pilot"


# Proxy routes so the Vertex AI Console Playground (reasoning_engine SDK) can
# talk to this agent alongside the native adk_api routes.
attach_reasoning_engine_routes(app)


@app.post("/feedback")
def collect_feedback(feedback: Feedback) -> dict[str, str]:
    """Collect and log feedback."""
    logger.log_struct(feedback.model_dump(), severity="INFO")
    return {"status": "success"}


# --- CUSTOM ENDPOINTS FOR PDF UPLOAD & FRONTEND ---
import json
import pypdf
from pydantic import BaseModel
from fastapi import UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from google.genai import types

class ResumeRequest(BaseModel):
    session_id: str
    response: str

# Remove any pre-registered root route to let our custom HTML serve at root
app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != "/"]

# Serve index.html at root
@app.get("/", response_class=HTMLResponse)
async def get_index():
    index_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r") as f:
            return f.read()
    return "<h1>ResumePilot AI static/index.html not found.</h1>"

# Mount static folder
static_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app.mount("/static", StaticFiles(directory=static_path), name="static")

@app.post("/analyze_pdf")
async def analyze_pdf(
    request: Request,
    file: UploadFile = File(...),
    job_description: str = Form("")
):
    try:
        # 1. Parse PDF using pypdf
        reader = pypdf.PdfReader(file.file)
        resume_text = ""
        for page in reader.pages:
            text = page.extract_text()
            if text:
                resume_text += text + "\n"
        
        if not resume_text.strip():
            return JSONResponse(
                status_code=400,
                content={"error": "Could not extract text from the PDF. Please check if it's scanned or empty."}
            )
        
        logger.info(f"Resume parsed successfully. Length: {len(resume_text)} chars")
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Failed to parse PDF: {str(e)}"})

    runner = request.app.state.runner
    app_name = request.app.state.agent_app_name

    # 2. Create session
    session = await runner.session_service.create_session(
        app_name=app_name, user_id="web_user"
    )

    # 3. Format message
    input_payload = {
        "resume_text": resume_text,
        "job_description": job_description
    }

    # 4. Trigger runner
    final_report = ""
    is_paused = False
    interrupt_msg = ""

    try:
        is_paused = False
        interrupt_msg = ""
        async for event in runner.run_async(
            user_id="web_user",
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part.from_text(text=json.dumps(input_payload))])
        ):
            # Check if this event represents a RequestInput interrupt (HITL)
            fc = event.content.parts[0].function_call if (event.content and event.content.parts) else None
            if fc and fc.name == "adk_request_input":
                is_paused = True
                interrupt_msg = fc.args.get("message", "Awaiting user confirmation") if fc.args else "Awaiting user confirmation"
                break
            if event.output is not None:
                final_report = str(event.output)

        if is_paused:
            return {
                "status": "paused",
                "session_id": session.id,
                "message": interrupt_msg
            }

        if "Security Error" in final_report or "Blocked" in final_report:
            return {
                "status": "blocked",
                "message": final_report
            }

        return {
            "status": "completed",
            "session_id": session.id,
            "report": final_report
        }

    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Analysis failed: {str(e)}"})


@app.post("/resume_session")
async def resume_session_endpoint(
    request: Request,
    body: ResumeRequest
):
    runner = request.app.state.runner
    
    new_message = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    name="confirm_job_match",
                    id="confirm_job_match",
                    response={"response": body.response}
                )
            )
        ]
    )

    final_report = ""
    try:
        async for event in runner.run_async(
            user_id="web_user",
            session_id=body.session_id,
            new_message=new_message
        ):
            if event.output is not None:
                final_report = str(event.output)

        return {
            "status": "completed",
            "report": final_report
        }
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Failed to resume analysis: {str(e)}"})


# Main execution
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

