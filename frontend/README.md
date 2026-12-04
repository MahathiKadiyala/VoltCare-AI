# VoltCare AI customer chat

This React, TypeScript, and Vite frontend talks to the existing public FastAPI
chat endpoint. It does not expose or call owner APIs.

## Run locally

From this directory:

```powershell
npm install
Copy-Item .env.example .env.local
npm run dev
```

Set `VITE_API_BASE_URL` in `.env.local` to the FastAPI origin if it is not
running at `http://localhost:8000`. Configure the backend CORS allow-list to
include the frontend origin, such as `http://localhost:5173`. Use the same
hostname for the frontend and API during local owner sign-in so the backend's
`SameSite=Lax` owner cookies are sent with API requests.

## Chat session behavior

- Messages are sent to `POST /api/public/chat`.
- The capability token and conversation ID are kept in `sessionStorage` only
  for the current browser tab. Chat messages and contact details are not saved
  in browser storage.
- The token is sent in the `X-Conversation-Token` header when continuing an
  existing conversation.
- A booking proposal is shown as awaiting owner approval, never as a confirmed
  appointment. The existing API supports one booking proposal per conversation.
- The assistant response and agent name come from the backend; the frontend
  does not simulate agent replies.

## Owner dashboard

Open `/owner` to sign in or restore an existing owner session. The dashboard
uses the authenticated `/api/auth` and `/api/owner` routes. The browser sends
the server-managed `HttpOnly` session cookie; the owner password and CSRF
token are not written to browser storage. State-changing requests send the
backend CSRF token in `X-CSRF-Token`.

The dashboard includes live overview counts, enquiries, service requests,
booking proposals, appointments, complaints, services, configured appointment
slots, and agent activity. Business status history and a related business
record reference for agent activity are not supplied by the current owner API.

## Build and lint

```powershell
npm run build
npm run lint
```
