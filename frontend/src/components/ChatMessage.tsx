import { Bot } from 'lucide-react'
import type { ChatStatus } from '../api/chat'
import './ChatMessage.css'

export interface ChatEntry {
  id: string
  role: 'user' | 'assistant'
  content: string
  agentName?: string | null
  status?: ChatStatus
  requiresMoreInformation?: boolean
  bookingAwaitingOwnerApproval?: boolean
  proposalReference?: string | null
}

const statusLabels: Record<ChatStatus, string> = {
  completed: 'Completed',
  needs_input: 'More information needed',
  awaiting_owner_approval: 'Awaiting owner approval',
  unavailable: 'Unavailable',
}

function FormattedMessageBody({ content }: { content: string }) {
  if (content.startsWith('Configured active services:')) {
    const body = content.slice('Configured active services:'.length).trim()
    const items = body.split('; ').map((item) => item.trim()).filter(Boolean)
    if (items.length > 1) {
      return (
        <div className="message-structured">
          <strong className="message-structured-heading">Configured active services</strong>
          <ul className="message-structured-list">
            {items.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      )
    }
  }

  const lines = content.split('\n')
  const bulletLines = lines.filter((line) => /^\s*[-*•]\s+/.test(line))
  if (bulletLines.length >= 2) {
    return (
      <div className="message-structured">
        {lines.map((line, index) => {
          const trimmed = line.trim()
          if (!trimmed) return null
          if (/^[-*•]\s+/.test(trimmed)) {
            return (
              <div key={`${index}-${trimmed}`} className="message-bullet-item">
                <span aria-hidden="true">•</span>
                <span>{trimmed.replace(/^[-*•]\s+/, '')}</span>
              </div>
            )
          }
          return <p key={`${index}-${trimmed}`}>{trimmed}</p>
        })}
      </div>
    )
  }

  return <p>{content}</p>
}

export function ChatMessage({ message }: { message: ChatEntry }) {
  const isAgent = message.role === 'assistant'

  return (
    <article className={`message-row ${isAgent ? 'assistant-row' : 'user-row'}`}>
      {isAgent && (
        <span className="message-avatar" aria-hidden="true">
          <Bot size={20} strokeWidth={2.2} />
        </span>
      )}
      <div className={`message-content ${isAgent ? 'assistant-content' : 'user-content'}`}>
        <div className="message-speaker">
          {isAgent ? 'VoltCare AI agent' : 'You'}
          {isAgent && message.agentName && (
            <span className="agent-label">{message.agentName}</span>
          )}
        </div>
        <div className="message-bubble">
          <FormattedMessageBody content={message.content} />
        </div>
        {isAgent && message.status && (
          <div className="message-meta">
            <span className={`status-label status-${message.status}`}>
              {statusLabels[message.status]}
            </span>
            {message.requiresMoreInformation && (
              <span className="meta-note">Please reply with the requested details.</span>
            )}
            {message.bookingAwaitingOwnerApproval && (
              <span className="approval-note">
                This proposal is not a confirmed appointment.
              </span>
            )}
            {message.proposalReference && (
              <span className="proposal-reference">
                Proposal reference: <strong>{message.proposalReference}</strong>
              </span>
            )}
          </div>
        )}
      </div>
    </article>
  )
}
