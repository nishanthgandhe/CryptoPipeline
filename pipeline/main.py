"""
FastAPI wrapper for CryptoPipeline backend
Converts the Python scripts into web API endpoints for deployment
"""
from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import os
import sys
import asyncio
import secrets
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, Optional
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="CryptoPipeline API",
    description="Runs the CryptoPipeline scripts (ingest, forecast) as background jobs. Admin routes require a bearer token.",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

PIPELINE_DIR = Path(__file__).resolve().parent
# Same order as .github/workflows/pipeline.yml.
PIPELINE_STEPS = ["migrate.py", "ingest.py", "generate_insight.py"]

pipeline_status = {
    "is_running": False,
    "last_run": None,
    "last_error": None,
    "progress": ""
}

def require_admin(authorization: Optional[str] = Header(default=None)) -> None:
    """Allow the request only with `Authorization: Bearer <ADMIN_TOKEN>`.

    Fails closed: if ADMIN_TOKEN is not configured, admin routes return 503.
    """
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Admin routes are disabled: ADMIN_TOKEN is not configured")

    scheme, _, supplied = (authorization or "").partition(" ")
    if scheme != "Bearer" or not supplied or not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


class PipelineResponse(BaseModel):
    success: bool
    message: str
    timestamp: str
    details: Dict[str, Any] = None
    error: Dict[str, Any] = None

@app.get("/")
async def root():
    """Health check endpoint"""
    return {
        "message": "CryptoPipeline API is running",
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": "1.0.0"
    }

@app.get("/status")
async def get_status():
    """Get current pipeline status"""
    return {
        "is_running": pipeline_status["is_running"],
        "last_run": pipeline_status["last_run"],
        "last_error": pipeline_status["last_error"],
        "progress": pipeline_status["progress"]
    }

async def run_python_script(script_name: str) -> tuple[str, str, int]:
    """Run a Python script asynchronously"""
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable, script_name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=PIPELINE_DIR,
        )
        
        stdout, stderr = await process.communicate()
        return stdout.decode(), stderr.decode(), process.returncode
    except Exception as e:
        return "", str(e), 1

async def run_steps() -> dict[str, str]:
    """Run PIPELINE_STEPS in order and return each step's stdout tail.

    A failed migration stops the run (the schema may be wrong). Otherwise every step runs
    even if an earlier one failed, so one failing symbol in ingest doesn't block forecasts
    for the rest; the run still raises at the end. Same policy as the workflow.
    """
    outputs: dict[str, str] = {}
    errors: list[str] = []
    for step in PIPELINE_STEPS:
        pipeline_status["progress"] = f"Running {step}..."
        stdout, stderr, returncode = await run_python_script(step)
        outputs[step] = stdout[-500:] if stdout else "No output"
        if returncode != 0:
            errors.append(f"{step} failed: {stderr[-500:]}")
            if step == "migrate.py":
                break
        else:
            logger.info("%s completed", step)
    if errors:
        raise Exception("; ".join(errors))
    return outputs


async def run_pipeline_background():
    """Run the complete data pipeline in background"""
    try:
        pipeline_status["is_running"] = True
        logger.info("Starting data pipeline...")
        await run_steps()
        pipeline_status["progress"] = "Pipeline completed successfully"
        pipeline_status["last_run"] = datetime.now(timezone.utc).isoformat()
        pipeline_status["last_error"] = None
        
    except Exception as e:
        logger.error(f"Pipeline failed: {e}")
        pipeline_status["last_error"] = str(e)
        pipeline_status["progress"] = f"Pipeline failed: {str(e)}"
    finally:
        pipeline_status["is_running"] = False

@app.post("/refresh-data", response_model=PipelineResponse, dependencies=[Depends(require_admin)])
async def refresh_data(background_tasks: BackgroundTasks):
    """Trigger the complete data pipeline refresh"""
    
    if pipeline_status["is_running"]:
        raise HTTPException(
            status_code=409, 
            detail="Pipeline is already running. Please wait for completion."
        )
    
    background_tasks.add_task(run_pipeline_background)
    
    return PipelineResponse(
        success=True,
        message="Data pipeline started successfully",
        timestamp=datetime.now(timezone.utc).isoformat(),
        details={
            "estimated_duration": "10-15 minutes",
            "steps": PIPELINE_STEPS,
            "note": "Check /status endpoint for progress updates"
        }
    )

@app.post("/refresh-data-sync", response_model=PipelineResponse, dependencies=[Depends(require_admin)])
async def refresh_data_sync():
    
    if pipeline_status["is_running"]:
        raise HTTPException(
            status_code=409, 
            detail="Pipeline is already running. Please wait for completion."
        )
    
    try:
        pipeline_status["is_running"] = True
        logger.info("Starting synchronous data pipeline...")
        outputs = await run_steps()
        pipeline_status["progress"] = "Pipeline completed successfully"
        pipeline_status["last_run"] = datetime.now(timezone.utc).isoformat()
        pipeline_status["last_error"] = None
        
        return PipelineResponse(
            success=True,
            message="Data pipeline completed successfully",
            timestamp=datetime.now(timezone.utc).isoformat(),
            details={
                "steps_completed": PIPELINE_STEPS,
                "outputs": outputs,
            }
        )
        
    except Exception as e:
        logger.error(f"Synchronous pipeline failed: {e}")
        pipeline_status["last_error"] = str(e)
        pipeline_status["progress"] = f"Pipeline failed: {str(e)}"
        
        raise HTTPException(
            status_code=500,
            detail=f"Pipeline execution failed: {str(e)}"
        )
    finally:
        pipeline_status["is_running"] = False

@app.post("/ingest-only", dependencies=[Depends(require_admin)])
async def ingest_only():
    if pipeline_status["is_running"]:
        raise HTTPException(
            status_code=409, 
            detail="Pipeline is already running"
        )
    
    try:
        pipeline_status["is_running"] = True
        pipeline_status["progress"] = "Running data ingestion..."
        
        stdout, stderr, returncode = await run_python_script("ingest.py")
        
        if returncode != 0:
            raise HTTPException(
                status_code=500,
                detail=f"Ingestion failed: {stderr}"
            )
        
        return PipelineResponse(
            success=True,
            message="Data ingestion completed successfully",
            timestamp=datetime.now(timezone.utc).isoformat(),
            details={"stdout": stdout[-1000:], "stderr": stderr[-500:] if stderr else None}
        )
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        pipeline_status["is_running"] = False

@app.post("/generate-forecasts", dependencies=[Depends(require_admin)])
async def generate_forecasts():
    if pipeline_status["is_running"]:
        raise HTTPException(
            status_code=409, 
            detail="Pipeline is already running"
        )
    
    try:
        pipeline_status["is_running"] = True
        pipeline_status["progress"] = "Generating forecasts..."
        
        stdout, stderr, returncode = await run_python_script("generate_insight.py")
        
        if returncode != 0:
            raise HTTPException(
                status_code=500,
                detail=f"Forecast generation failed: {stderr}"
            )
        
        return PipelineResponse(
            success=True,
            message="Forecast generation completed successfully",
            timestamp=datetime.now(timezone.utc).isoformat(),
            details={"stdout": stdout[-1000:], "stderr": stderr[-500:] if stderr else None}
        )
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        pipeline_status["is_running"] = False

@app.get("/health")
async def health_check():
    try:
        # Check if we can import required modules
        import psycopg
        import pandas as pd
        import xgboost as xgb
        
        return {
            "status": "healthy",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "dependencies": {
                "psycopg": "available",
                "pandas": "available", 
                "xgboost": "available"
            },
            "environment": {
                "python_version": os.sys.version,
                "working_directory": os.getcwd()
            }
        }
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"Health check failed: {str(e)}"
        )

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
