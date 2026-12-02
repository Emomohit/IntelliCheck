
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from analyzer.similarity import compare_texts, split_sentences


app = FastAPI(
    title="IntelliCheck API",
    description="AI Powered Plagiarism and Document Similarity Detection",
    version="1.1"
)


class DocumentRequest(BaseModel):
    document1: str = Field(min_length=1)
    document2: str = Field(min_length=1)


@app.get("/")
def home():
    return {
        "message": "Welcome to IntelliCheck API",
        "status": "Running successfully"
    }


@app.post("/compare")
def compare_documents(data: DocumentRequest):
    try:
        return compare_texts(data.document1, data.document2)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc) or "Documents do not contain enough meaningful text."
        )
