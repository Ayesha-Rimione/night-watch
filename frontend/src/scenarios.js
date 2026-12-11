const ruleTakeoverDecline = {
  id: 'R-ATO-02',
  priority: 10,
  enabled: true,
  text: "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.",
}

const ruleTakeoverHold = {
  id: 'R-ATO-03',
  priority: 20,
  enabled: true,
  text: "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
}

export function sessionStartEvent(sessionId, now = new Date(), includeHoldRule = false, accountId = 'A-113') {
  const start = addMinutes(now, -35)
  const end = addMinutes(now, 360)
  return {
    session_id: sessionId,
    seq: 1,
    type: 'SESSION_START',
    ts: dhakaTimestamp(start),
    received_at: dhakaTimestamp(start),
    config: {
      night_start: dhakaTimestamp(start),
      night_end: dhakaTimestamp(end),
      hold_capacity_per_hour: 5,
      gap_timeout_ms: 1500,
      accounts: [{ account_id: accountId, customer_id: 'C-113', balance: 80000 }],
      rules: {
        version: includeHoldRule ? 'R-2' : 'R-1',
        default: { decision: 'APPROVE', reason: 'NONE' },
        rules: includeHoldRule ? [ruleTakeoverDecline, ruleTakeoverHold] : [ruleTakeoverDecline],
      },
    },
  }
}

export function signalEvent(sessionId, seq, type, timestamp) {
  const base = {
    session_id: sessionId,
    seq,
    type,
    ts: dhakaTimestamp(timestamp),
    received_at: dhakaTimestamp(timestamp),
    customer: {
      id: 'C-113',
      segment: 'SALARIED',
      age_band: '26-35',
      avg_monthly_out: 30000,
      home_geo: 'Rajshahi',
      account_age_days: 1460,
      last_active_days: 1,
    },
  }
  if (type === 'LOGIN') return { ...base, device_id: 'D-ff02', geo: 'Dhaka', success: false }
  return base
}

export function transferEvent({ sessionId, seq, timestamp, amount, counterpartyId = 'X-771', accountId = 'A-113' }) {
  return {
    session_id: sessionId,
    seq,
    type: 'TRANSFER',
    ts: dhakaTimestamp(timestamp),
    received_at: dhakaTimestamp(timestamp),
    customer: {
      id: 'C-113',
      segment: 'SALARIED',
      age_band: '26-35',
      avg_monthly_out: 30000,
      home_geo: 'Rajshahi',
      account_age_days: 1460,
      last_active_days: 1,
    },
    account_id: accountId,
    rail: 'NPSB',
    device_id: 'D-ff02',
    geo: 'Dhaka',
    counterparty: {
      account_id: counterpartyId,
      bank: 'Eastern Bank',
      name: 'Rakib Traders',
      first_seen: null,
    },
    amount,
  }
}

export function dhakaTimestamp(date) {
  const shifted = new Date(date.getTime() + 6 * 60 * 60 * 1000)
  const digits = [
    shifted.getUTCFullYear(),
    String(shifted.getUTCMonth() + 1).padStart(2, '0'),
    String(shifted.getUTCDate()).padStart(2, '0'),
  ]
  const time = [
    String(shifted.getUTCHours()).padStart(2, '0'),
    String(shifted.getUTCMinutes()).padStart(2, '0'),
    String(shifted.getUTCSeconds()).padStart(2, '0'),
  ]
  return `${digits[0]}-${digits[1]}-${digits[2]}T${time.join(':')}+06:00`
}

function addMinutes(date, minutes) {
  return new Date(date.getTime() + minutes * 60_000)
}

export function newSessionId() {
  return `NW-${Date.now().toString(36).toUpperCase()}-${Math.random().toString(36).slice(2, 6).toUpperCase()}`
}

export function dhakaInputValue(date = new Date()) {
  const shifted = new Date(date.getTime() + 6 * 60 * 60 * 1000)
  return `${shifted.getUTCFullYear()}-${String(shifted.getUTCMonth() + 1).padStart(2, '0')}-${String(shifted.getUTCDate()).padStart(2, '0')}T${String(shifted.getUTCHours()).padStart(2, '0')}:${String(shifted.getUTCMinutes()).padStart(2, '0')}`
}

export function parseDhakaInput(value) {
  return new Date(`${value}:00+06:00`)
}