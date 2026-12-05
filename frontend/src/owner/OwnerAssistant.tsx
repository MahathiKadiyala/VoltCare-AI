import { useState, type FormEvent, type MouseEvent as ReactMouseEvent } from 'react'
import {
  Activity,
  AlertTriangle,
  Bot,
  CalendarCheck,
  CheckCircle2,
  ClipboardList,
  HelpCircle,
  Maximize2,
  MessageSquareText,
  Mic,
  MicOff,
  Minimize2,
  Minus,
  Send,
  ShieldCheck,
  Wrench,
  X,
} from 'lucide-react'
import {
  OwnerApiError,
  ownerApi,
  type OwnerAssistantActionProposal,
} from '../api/owner'
import ownerAssistantAvatar from '../assets/owner-assistant-avatar.png'
import { useVoiceInput } from '../hooks/useVoiceInput'

type AssistantTurn = {
  id: string
  role: 'user' | 'assistant'
  text: string
  proposedAction?: OwnerAssistantActionProposal | null
  actionStatus?: 'pending' | 'confirmed' | 'cancelled'
  actionResult?: string | null
}

const SUGGESTED_QUESTIONS = [
  { label: 'Show pending bookings.', icon: CalendarCheck },
  { label: 'Summarize recent enquiries.', icon: MessageSquareText },
  { label: 'Which complaints need attention?', icon: AlertTriangle },
  { label: "Give me today's operational summary.", icon: Activity },
  { label: 'Help me configure a new service.', icon: Wrench },
  { label: 'Explain how to approve a booking.', icon: HelpCircle },
] as const

type OwnerAssistantProps = {
  isOpen: boolean
  isMinimized: boolean
  isExpanded: boolean
  onOpen: () => void
  onMinimize: () => void
  onClose: () => void
  onToggleExpand: () => void
  onResizeStart: (event: ReactMouseEvent<HTMLDivElement>) => void
  onActionExecuted?: () => void
  onUnauthorized?: () => void
}

export function OwnerAssistant({
  isOpen,
  isMinimized,
  isExpanded,
  onOpen,
  onMinimize,
  onClose,
  onToggleExpand,
  onResizeStart,
  onActionExecuted,
  onUnauthorized,
}: OwnerAssistantProps) {
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [executingId, setExecutingId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [turns, setTurns] = useState<AssistantTurn[]>([])
  const voice = useVoiceInput({
    onTranscript: (transcript) => {
      setInput((prev) => (prev.trim() ? `${prev.trim()} ${transcript}` : transcript))
    },
  })
  const isListening = voice.status === 'listening'

  async function sendMessage(text: string) {
    const trimmed = text.trim()
    if (!trimmed || busy) return
    setError(null)
    setBusy(true)
    const userTurn: AssistantTurn = {
      id: `u-${Date.now()}`,
      role: 'user',
      text: trimmed,
    }
    setTurns((prev) => [...prev, userTurn])
    setInput('')

    try {
      const response = await ownerApi.askAssistant(trimmed)
      setTurns((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: 'assistant',
          text: response.reply,
          proposedAction: response.proposed_action,
          actionStatus: response.proposed_action ? 'pending' : undefined,
        },
      ])
    } catch (err) {
      if (err instanceof OwnerApiError && err.status === 401 && onUnauthorized) {
        onUnauthorized()
        return
      }
      setError(
        err instanceof Error
          ? err.message
          : 'Unable to reach VoltCare Owner Assistant.',
      )
    } finally {
      setBusy(false)
    }
  }

  async function handleConfirmAction(
    turnId: string,
    action: OwnerAssistantActionProposal,
  ) {
    if (executingId) return
    setExecutingId(turnId)
    setError(null)
    try {
      const result = await ownerApi.executeAssistantAction(action)
      const statusText =
        typeof result.status === 'string'
          ? `Confirmed: ${result.status}`
          : 'Action executed successfully.'
      setTurns((prev) =>
        prev.map((turn) =>
          turn.id === turnId
            ? { ...turn, actionStatus: 'confirmed', actionResult: statusText }
            : turn,
        ),
      )
      onActionExecuted?.()
    } catch (err) {
      if (err instanceof OwnerApiError && err.status === 401 && onUnauthorized) {
        onUnauthorized()
        return
      }
      setError(
        err instanceof Error ? err.message : 'Failed to execute proposed action.',
      )
    } finally {
      setExecutingId(null)
    }
  }

  function handleCancelAction(turnId: string) {
    setTurns((prev) =>
      prev.map((turn) =>
        turn.id === turnId
          ? { ...turn, actionStatus: 'cancelled', actionResult: 'Cancelled by owner.' }
          : turn,
      ),
    )
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    void sendMessage(input)
  }

  if (!isOpen || isMinimized) {
    return (
      <button
        type="button"
        className="owner-assistant-fab"
        onClick={onOpen}
        aria-label={isMinimized ? 'Restore VoltCare Owner Assistant' : 'Open VoltCare Owner Assistant'}
      >
        <Bot size={20} aria-hidden="true" />
        <span>{isMinimized ? 'Restore Assistant' : 'Owner Assistant'}</span>
      </button>
    )
  }

  return (
    <aside
      className="owner-assistant-panel"
      aria-label="VoltCare Owner Assistant"
    >
      <div
        className="owner-assistant-resizer"
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize Owner Assistant panel"
        onMouseDown={onResizeStart}
      />
      <header className="owner-assistant-header">
        <div className="owner-assistant-identity">
          <div className="owner-assistant-avatar" aria-hidden="true">
            <Bot size={22} />
          </div>
          <div>
            <h2>VoltCare AI</h2>
            <p>Owner Assistant</p>
          </div>
        </div>
        <div className="owner-assistant-header-actions">
          <span className="owner-assistant-online">Online</span>
          <button
            type="button"
            className="owner-assistant-close"
            onClick={onMinimize}
            aria-label="Minimize Owner Assistant"
            title="Minimize"
          >
            <Minus size={15} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="owner-assistant-close"
            onClick={onToggleExpand}
            aria-label={isExpanded ? 'Restore default width' : 'Expand Owner Assistant'}
            title={isExpanded ? 'Restore width' : 'Expand'}
          >
            {isExpanded ? <Minimize2 size={15} aria-hidden="true" /> : <Maximize2 size={15} aria-hidden="true" />}
          </button>
          <button
            type="button"
            className="owner-assistant-close"
            onClick={onClose}
            aria-label="Close Owner Assistant"
            title="Close"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="owner-assistant-body">
        <div className="owner-assistant-hero-avatar">
          <img
            src={ownerAssistantAvatar}
            alt="VoltCare AI Owner Assistant"
          />
        </div>
        <div className="owner-assistant-greeting">
          <div className="owner-assistant-mini-bot" aria-hidden="true">
            <Bot size={16} />
          </div>
          <div className="owner-assistant-bubble">
            <p>Hello! How can I help you today?</p>
          </div>
        </div>

        {turns.length === 0 ? (
          <div className="owner-assistant-suggestions" role="list">
            {SUGGESTED_QUESTIONS.map(({ label, icon: Icon }) => (
              <button
                key={label}
                type="button"
                className="owner-assistant-suggestion"
                onClick={() => void sendMessage(label)}
                disabled={busy}
              >
                <Icon size={15} aria-hidden="true" />
                <span>{label}</span>
              </button>
            ))}
          </div>
        ) : (
          <div className="owner-assistant-thread">
            {turns.map((turn) => (
              <div
                key={turn.id}
                className={`owner-assistant-turn owner-assistant-turn-${turn.role}`}
              >
                <div className="owner-assistant-turn-bubble">
                  {turn.text.split('\n').map((line, idx) => (
                    <p key={idx}>{line}</p>
                  ))}
                </div>
                {turn.proposedAction && (
                  <div className="owner-assistant-proposal">
                    <div className="owner-assistant-proposal-title">
                      <ClipboardList size={14} aria-hidden="true" />
                      <span>{turn.proposedAction.label}</span>
                    </div>
                    <p>{turn.proposedAction.summary}</p>
                    {turn.actionStatus === 'pending' ? (
                      <div className="owner-assistant-proposal-actions">
                        <button
                          type="button"
                          className="owner-btn-primary"
                          onClick={() =>
                            void handleConfirmAction(turn.id, turn.proposedAction!)
                          }
                          disabled={executingId === turn.id}
                        >
                          {executingId === turn.id ? 'Executing...' : 'Confirm & Execute'}
                        </button>
                        <button
                          type="button"
                          className="owner-btn-secondary"
                          onClick={() => handleCancelAction(turn.id)}
                          disabled={executingId === turn.id}
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <p className="owner-assistant-action-result">
                        <CheckCircle2 size={14} aria-hidden="true" />
                        <span>{turn.actionResult}</span>
                      </p>
                    )}
                  </div>
                )}
              </div>
            ))}
            {busy && (
              <div className="owner-assistant-loading">
                Checking authorized records...
              </div>
            )}
          </div>
        )}

        {error && (
          <div className="owner-assistant-error" role="alert">
            {error}
          </div>
        )}
      </div>

      {(isListening || voice.errorMessage) && (
        <div className="owner-assistant-voice-status" role="status">
          {isListening ? 'Listening... speak now, then review before sending.' : voice.errorMessage}
        </div>
      )}
      <form className="owner-assistant-composer" onSubmit={handleSubmit}>
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask me anything..."
          aria-label="Ask VoltCare Owner Assistant"
          disabled={busy}
        />
        <button
          type="button"
          className={`owner-assistant-mic${isListening ? ' is-recording' : ''}`}
          onClick={isListening ? voice.stop : voice.start}
          disabled={!voice.isSupported || busy}
          aria-label={isListening ? 'Stop voice input' : 'Start voice input'}
          title={voice.isSupported ? 'Voice input' : 'Voice input is not supported in this browser'}
        >
          {isListening ? <MicOff size={16} aria-hidden="true" /> : <Mic size={16} aria-hidden="true" />}
        </button>
        <button
          type="submit"
          disabled={busy || !input.trim()}
          aria-label="Send message to Owner Assistant"
        >
          <Send size={16} aria-hidden="true" />
        </button>
      </form>
      <footer className="owner-assistant-footer">
        <ShieldCheck size={13} aria-hidden="true" />
        <span>Your data is secure · Owner-only access</span>
      </footer>
    </aside>
  )
}
