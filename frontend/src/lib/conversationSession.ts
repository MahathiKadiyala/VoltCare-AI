import type { ConversationCredentials } from '../api/chat'

const storageKey = 'voltcare.customer-chat.session.v1'
const uuidV4Pattern =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const capabilityPattern = /^[A-Za-z0-9_-]{32,128}$/

export interface ConversationSession extends ConversationCredentials {
  bookingAwaitingOwnerApproval: boolean
}

export function loadConversationSession(): ConversationSession | null {
  try {
    const stored = window.sessionStorage.getItem(storageKey)
    if (!stored) return null

    const parsed: unknown = JSON.parse(stored)
    if (
      typeof parsed !== 'object' ||
      parsed === null ||
      !('conversationId' in parsed) ||
      !('capabilityToken' in parsed) ||
      !('bookingAwaitingOwnerApproval' in parsed) ||
      typeof parsed.conversationId !== 'string' ||
      !uuidV4Pattern.test(parsed.conversationId) ||
      typeof parsed.capabilityToken !== 'string' ||
      !capabilityPattern.test(parsed.capabilityToken) ||
      typeof parsed.bookingAwaitingOwnerApproval !== 'boolean'
    ) {
      window.sessionStorage.removeItem(storageKey)
      return null
    }

    return {
      conversationId: parsed.conversationId,
      capabilityToken: parsed.capabilityToken,
      bookingAwaitingOwnerApproval: parsed.bookingAwaitingOwnerApproval,
    }
  } catch {
    return null
  }
}

export function saveConversationSession(
  session: ConversationSession,
): boolean {
  try {
    window.sessionStorage.setItem(storageKey, JSON.stringify(session))
    return true
  } catch {
    return false
  }
}

export function clearConversationSession(): void {
  try {
    window.sessionStorage.removeItem(storageKey)
  } catch {
    return
  }
}
