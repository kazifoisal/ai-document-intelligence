# API `/api/v1` Curl Examples

Base setup (configure `API_KEY` in `.env`, or log in via `/api/v1/auth/token` for a JWT):

```bash
export BASE_URL="http://localhost:8000"
export API_KEY="your-configured-api-key"
```

Interactive OpenAPI documentation is available at:
- Swagger UI (supports **Authorize** with both `X-API-Key` and OAuth2 Bearer): `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

Every error response returns a uniform envelope and echoes `X-Request-ID`:
```json
{
  "code": "not_found",
  "message": "document not found",
  "details": {},
  "request_id": "9f8c2a1b4d7e6032"
}
```

---

## 1. Authentication

### Exchange username/password for JWT
```bash
TOKEN=$(curl -fsS -X POST "${BASE_URL}/api/v1/auth/token" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=admin" \
  --data-urlencode "password=your-admin-password" \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['access_token'])")
```

### Verify active caller (`X-API-Key` or `Authorization: Bearer`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/auth/me" | jq .
curl -sS -H "Authorization: Bearer ${TOKEN}" "${BASE_URL}/api/v1/auth/me" | jq .
```

---

## 2. Documents Workflow (`/api/v1/documents`)

### Upload single or multiple files (`POST /api/v1/documents`)
```bash
curl -sS -X POST "${BASE_URL}/api/v1/documents" \
  -H "X-API-Key: ${API_KEY}" \
  -H "X-Request-ID: req-upload-001" \
  -F "files=@samples/01_clean_digital_invoice.pdf" \
  -F "files=@samples/02_scanned_invoice.pdf" | jq .
```

### List documents with filters & pagination (`GET /api/v1/documents`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/documents?status=completed&supplier=Acme&date_from=2026-01-01&date_to=2026-12-31&invoice_number=INV&min_total=10.00&max_total=50000.00&limit=20&offset=0" \
  | jq .
```

### Get metadata, status & per-stage progress (`GET /api/v1/documents/{id}`)
```bash
export DOC_ID="<uuid-from-upload>"
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}" | jq .
```

### Stream live SSE progress & stage logs (`GET /api/v1/documents/{id}/events`)
```bash
curl -N -H "X-API-Key: ${API_KEY}" -H "Accept: text/event-stream" \
  "${BASE_URL}/api/v1/documents/${DOC_ID}/events"
```

### Get consolidated result (`GET /api/v1/documents/{id}/result`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/documents/${DOC_ID}/result?pages_limit=20&pages_offset=0" | jq .
```

### Get stage-by-stage timeline (`GET /api/v1/documents/{id}/history`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}/history" | jq .
```

### Apply manual correction (`PATCH /api/v1/documents/{id}/result`)
Creates a new extraction version, re-runs validation rules, and records `corrected_by` and `corrected_at`:
```bash
curl -sS -X PATCH "${BASE_URL}/api/v1/documents/${DOC_ID}/result" \
  -H "X-API-Key: ${API_KEY}" \
  -H "Content-Type: application/json" \
  -d '{
    "total": "119.00",
    "invoice_date": "2026-11-15",
    "correction_note": "Confirmed against signed invoice PDF"
  }' | jq .
```

### Reprocess one document (`POST /api/v1/documents/{id}/reprocess`)
```bash
curl -sS -X POST -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/documents/${DOC_ID}/reprocess" | jq .
```

### Reprocess all failed documents (`POST /api/v1/documents/reprocess-failed`)
```bash
curl -sS -X POST -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/documents/reprocess-failed?limit=100" | jq .
```

### Delete a document (`DELETE /api/v1/documents/{id}`)
```bash
curl -i -X DELETE -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}"
```

---

## 3. Search & Observability

### Search (`GET /api/v1/search?q=&mode=keyword|semantic|hybrid`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/search?q=consulting&mode=hybrid&top_k=10" | jq .
curl -sS -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/search?q=INV-2026&mode=keyword&top_k=5" | jq .
curl -sS -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/search?q=server+maintenance&mode=semantic&top_k=5" | jq .
```

### Health check — DB, Redis, Celery Worker, LLM (`GET /api/v1/health`)
```bash
curl -sS "${BASE_URL}/api/v1/health" | jq .
```

### Processing metrics (`GET /api/v1/metrics`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/metrics" | jq .
```

### Non-secret active runtime config (`GET /api/v1/config`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/config" | jq .
```

### Celery queue & dead-letter stats (`GET /api/v1/queue/stats`)
```bash
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/queue/stats" | jq .
```

---

## 4. Failure Scenarios (Expected Error Payloads)

### Missing or invalid API key (`401 not_authenticated`)
```bash
curl -i "${BASE_URL}/api/v1/documents"
# Returns HTTP 401:
# {"code":"not_authenticated","message":"missing or invalid authentication credentials","details":{},"request_id":"..."}
```

### Wrong file type disguised with `.pdf` extension (`415 unsupported_file_type`)
```bash
printf 'MZ\x90\x00not a pdf' > /tmp/not_really_a.pdf
curl -i -X POST "${BASE_URL}/api/v1/documents" \
  -H "X-API-Key: ${API_KEY}" \
  -F "files=@/tmp/not_really_a.pdf"
rm -f /tmp/not_really_a.pdf
# Returns HTTP 415:
# {"code":"unsupported_file_type","message":"...","details":{},"request_id":"..."}
```

### Oversized file exceeding `MAX_UPLOAD_SIZE_MB` (`413 file_too_large`)
```bash
python3 -c "open('/tmp/huge.pdf','wb').write(b'%PDF-1.4\n' + b'0' * (102 * 1024 * 1024))"
curl -i -X POST "${BASE_URL}/api/v1/documents" \
  -H "X-API-Key: ${API_KEY}" \
  -F "files=@/tmp/huge.pdf"
rm -f /tmp/huge.pdf
# Returns HTTP 413:
# {"code":"file_too_large","message":"request body exceeds ... bytes","details":{"max_bytes":...},"request_id":"..."}
```

### Corrupted PDF (`202` queued -> terminal `failed` with `corrupted_file`)
```bash
BAD_DOC=$(curl -fsS -X POST "${BASE_URL}/api/v1/documents" \
  -H "X-API-Key: ${API_KEY}" \
  -F "files=@samples/09_corrupted.pdf" \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['jobs'][0]['document']['id'])")
sleep 2
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${BAD_DOC}" | jq '{status, error_message, stages}'
```

### Nonexistent document ID (`404 not_found`)
```bash
curl -i -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/documents/00000000-0000-0000-0000-000000000000"
# Returns HTTP 404:
# {"code":"not_found","message":"document not found","details":{},"request_id":"..."}
```
