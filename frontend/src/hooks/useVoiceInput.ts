import { useCallback, useEffect, useRef, useState } from 'react'

export type VoiceStatus = 'idle' | 'listening' | 'unsupported' | 'error'

interface SpeechRecognitionAlternativeLike {
  transcript: string
}

interface SpeechRecognitionResultLike {
  isFinal: boolean
  0: SpeechRecognitionAlternativeLike
}

interface SpeechRecognitionEventLike {
  resultIndex: number
  results: ArrayLike<SpeechRecognitionResultLike>
}

interface SpeechRecognitionErrorEventLike {
  error: string
}

interface SpeechRecognitionLike {
  continuous: boolean
  interimResults: boolean
  lang: string
  onstart: (() => void) | null
  onend: (() => void) | null
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null
  onresult: ((event: SpeechRecognitionEventLike) => void) | null
  start: () => void
  stop: () => void
  abort: () => void
}

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike

function getSpeechRecognitionConstructor(): SpeechRecognitionConstructor | null {
  if (typeof window === 'undefined') return null
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionConstructor
    webkitSpeechRecognition?: SpeechRecognitionConstructor
  }
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null
}

function mapSpeechError(errorCode: string): string {
  switch (errorCode) {
    case 'not-allowed':
    case 'service-not-allowed':
      return 'Microphone permission was denied. Allow microphone access in your browser settings or type your message.'
    case 'no-speech':
      return 'No speech was detected. Try speaking again or type your message.'
    case 'audio-capture':
      return 'No microphone was found. Check your audio device or type your message.'
    case 'network':
      return 'Voice recognition encountered a network error. Please try again or type your message.'
    case 'aborted':
      return ''
    default:
      return 'Voice input could not be completed. You can continue typing your message.'
  }
}

export function useVoiceInput({
  onTranscript,
}: {
  onTranscript: (text: string) => void
}) {
  const isSupported = getSpeechRecognitionConstructor() !== null
  const [status, setStatus] = useState<VoiceStatus>(
    isSupported ? 'idle' : 'unsupported',
  )
  const [interimText, setInterimText] = useState('')
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)
  const onTranscriptRef = useRef(onTranscript)

  useEffect(() => {
    onTranscriptRef.current = onTranscript
  }, [onTranscript])

  useEffect(() => {
    return () => {
      recognitionRef.current?.abort()
      recognitionRef.current = null
    }
  }, [])

  const stop = useCallback(() => {
    recognitionRef.current?.stop()
    setInterimText('')
    setStatus(isSupported ? 'idle' : 'unsupported')
  }, [isSupported])

  const start = useCallback(() => {
    const Recognition = getSpeechRecognitionConstructor()
    if (!Recognition) {
      setStatus('unsupported')
      setErrorMessage(
        'Voice input is not supported in this browser. You can type your message below.',
      )
      return
    }

    recognitionRef.current?.abort()
    setErrorMessage(null)
    setInterimText('')

    try {
      const recognition = new Recognition()
      recognition.continuous = true
      recognition.interimResults = true
      recognition.lang = navigator.language || 'en-US'

      recognition.onstart = () => {
        setStatus('listening')
        setErrorMessage(null)
      }

      recognition.onresult = (event) => {
        let finalChunk = ''
        let interimChunk = ''
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i]
          const transcript = result[0]?.transcript ?? ''
          if (result.isFinal) {
            finalChunk += transcript
          } else {
            interimChunk += transcript
          }
        }
        setInterimText(interimChunk.trim())
        if (finalChunk.trim()) {
          onTranscriptRef.current(finalChunk.trim())
        }
      }

      recognition.onerror = (event) => {
        const mapped = mapSpeechError(event.error)
        setInterimText('')
        if (mapped) {
          setStatus('error')
          setErrorMessage(mapped)
        } else {
          setStatus('idle')
        }
      }

      recognition.onend = () => {
        recognitionRef.current = null
        setInterimText('')
        setStatus((current) => (current === 'error' ? 'error' : 'idle'))
      }

      recognitionRef.current = recognition
      recognition.start()
    } catch {
      setStatus('error')
      setErrorMessage(
        'Could not start voice recognition. Check microphone permissions or type your message.',
      )
    }
  }, [])

  return {
    isSupported,
    status,
    interimText,
    errorMessage,
    start,
    stop,
  }
}
