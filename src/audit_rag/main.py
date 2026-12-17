"""Точка входа. Поиск и ответ подключаются следующими шагами."""

from fastapi import FastAPI

app = FastAPI(title="audit-rag", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def main() -> None:
    import uvicorn

    uvicorn.run("audit_rag.main:app", host="127.0.0.1", port=8091)
