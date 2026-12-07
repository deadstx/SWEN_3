"""End-to-end check of PDF upload, OCR, indexing and document search."""

import argparse
import json
from pathlib import Path
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


def request_json(url, method="GET", body=None, headers=None, timeout=10):
    request = Request(url, data=body, headers=headers or {}, method=method)
    with urlopen(request, timeout=timeout) as response:
        payload = response.read()
        return response.status, json.loads(payload) if payload else None


def upload_pdf(documents_url):
    pdf = Path(__file__).resolve().parent / "demo" / "HelloWorld.pdf"
    boundary = uuid4().hex
    filename = f"e2e-{uuid4().hex}.pdf"
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    )
    body = header.encode("ascii") + pdf.read_bytes()
    body += f"\r\n--{boundary}--\r\n".encode("ascii")
    status, uploaded = request_json(
        documents_url,
        method="POST",
        body=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    if status != 201 or not isinstance(uploaded, dict) or type(uploaded.get("id")) is not int:
        raise ValueError(f"Expected HTTP 201 and a numeric document ID, got {status}: {uploaded}")
    return uploaded["id"]


def wait_for_search_hit(documents_url, document_id, timeout):
    # This term appears in the PDF body and is absent from the upload filename.
    query = "summaries"
    search_url = f"{documents_url}/search?{urlencode({'q': query})}"
    deadline = time.monotonic() + timeout
    found_ids = []
    remaining = deadline - time.monotonic()
    while remaining > 0:
        _, results = request_json(search_url, timeout=min(remaining, 10))
        if not isinstance(results, list):
            raise ValueError(f"Expected a list of search results, got {results}")
        found_ids = [result["id"] for result in results]
        if document_id in found_ids:
            return

        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(2, remaining))
        remaining = deadline - time.monotonic()

    raise TimeoutError(
        f"Search for {query!r} did not return document {document_id} within "
        f"{timeout}s. Last result IDs: {found_ids}."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://localhost:8081")
    parser.add_argument("--timeout", type=int, default=120, help="Search timeout in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    documents_url = f"{args.base_url.rstrip('/')}/api/documents"
    try:
        document_id = upload_pdf(documents_url)
        try:
            print(f"Uploaded document {document_id}. Waiting for full-text search.", flush=True)
            wait_for_search_hit(documents_url, document_id, args.timeout)
        finally:
            request_json(f"{documents_url}/{document_id}", method="DELETE")
    except (OSError, URLError, ValueError, KeyError) as error:
        parser.exit(1, f"FAIL: {error}\n")

    print(f"PASS: Full-text search returned document {document_id}.")


if __name__ == "__main__":
    main()
