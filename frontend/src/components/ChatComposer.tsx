import { useCallback, type FormEvent, type KeyboardEvent } from 'react'
import { AlertCircle, Clock, Mic, MicOff, Send } from 'lucide-react'
import { useVoiceInput } from '../hooks/useVoiceInput'
import './ChatComposer.css'

interface ChatComposerProps {
  value: string
  isSending: boolean
  isAwaitingApproval: boolean
  onChange: (value: string) => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
  onCheckStatus: () => void
}

export function ChatComposer({
  value,
  isSending,
  isAwaitingApproval,
  onChange,
  onSubmit,
  onCheckStatus,
}: ChatComposerProps) {
  const appendTranscript = useCallback(
    (transcript: string) => {
      const trimmed = value.trimEnd()
      const nextValue = trimmed ? `${trimmed} ${transcript}` : transcript
      onChange(nextValue.slice(0, 4000))
    },
    [onChange, value],
  )

  const voice = useVoiceInput({ onTranscript: appendTranscript })
  const isListening = voice.status === 'listening'

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      if (isListening) voice.stop()
      event.currentTarget.form?.requestSubmit()
    }
  }

  function handleFormSubmit(event: FormEvent<HTMLFormElement>) {
    if (isListening) voice.stop()
    onSubmit(event)
  }

  if (isAwaitingApproval) {
    return (
      <div className="approval-check">
        <div className="approval-check-copy">
          <Clock size={20} aria-hidden="true" />
          <p>
            Your proposal is with the owner for review. You can check for an
            update; no appointment is confirmed yet.
          </p>
        </div>
        <button
          className="button button-primary check-status-button"
          type="button"
          onClick={onCheckStatus}
          disabled={isSending}
        >
          {isSending ? 'Checking…' : 'Check booking status'}
        </button>
      </div>
    )
  }

  return (
    <form className="chat-composer" onSubmit={handleFormSubmit}>
      <label className="sr-only" htmlFor="chat-message">
        Your message to the AI agent
      </label>
      <textarea
        id="chat-message"
        name="message"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        maxLength={4000}
        rows={2}
        placeholder="Write a message or use voice input…"
        disabled={isSending}
      />

      {isListening && (
        <div className="voice-status" role="status" aria-live="polite">
          <span className="voice-pulse" aria-hidden="true" />
          <span>
            Listening…{' '}
            {voice.interimText ? (
              <em>“{voice.interimText}”</em>
            ) : (
              'Speak clearly; text will appear above for review.'
            )}
          </span>
        </div>
      )}

      {voice.errorMessage && (
        <div className="voice-error" role="alert">
          <AlertCircle size={18} aria-hidden="true" />
          <span>{voice.errorMessage}</span>
        </div>
      )}

      <div className="composer-footer">
        <span className="composer-hint">
          {voice.isSupported
            ? 'Enter to send · Shift + Enter for new line · Voice converts to editable text'
            : 'Enter to send · Shift + Enter for new line'}
        </span>

        <div className="composer-actions">
          {voice.isSupported && (
            <button
              className={`button voice-button ${isListening ? 'voice-button-listening' : 'button-outline'}`}
              type="button"
              onClick={isListening ? voice.stop : voice.start}
              disabled={isSending}
              aria-pressed={isListening}
              aria-label={isListening ? 'Stop voice input' : 'Start voice input'}
              title={isListening ? 'Stop listening' : 'Speak your message'}
            >
              {isListening ? (
                <>
                  <MicOff size={18} aria-hidden="true" />
                  <span>Stop</span>
                </>
              ) : (
                <>
                  <Mic size={18} aria-hidden="true" />
                  <span>Voice</span>
                </>
              )}
            </button>
          )}

          <button
            className="button button-primary send-button"
            type="submit"
            disabled={isSending || value.trim().length === 0}
          >
            <span>{isSending ? 'Sending' : 'Send'}</span>
            <Send size={18} aria-hidden="true" />
          </button>
        </div>
      </div>
    </form>
  )
}
