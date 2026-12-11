export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'https://night-watch-ftft.onrender.com').replace(/\/$/, '')

export async function requestHealth() {
  const response = await fetch(`${API_BASE_URL}/health`, { headers: { Accept: 'application/json' } })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(body.error || `Health check failed (${response.status})`)
  return body
}

export async function postEvent(payload) {
  const response = await fetch(`${API_BASE_URL}/decide`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  })
  const body = await response.json().catch(() => ({ error: 'INVALID_RESPONSE' }))
  return { status: response.status, body }
}

export function explainConnectionError(error) {
  if (error instanceof TypeError) {
    return `The browser could not reach ${API_BASE_URL}. The service may be unavailable, or browser CORS policy may be blocking this origin. The backend must allow this frontend origin; this app does not bypass browser security.`
  }
  return error.message || 'The API request failed.'
}