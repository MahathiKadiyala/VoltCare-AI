import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import {
  AlertCircle,
  ArrowRight,
  BatteryCharging,
  CarFront,
  MessageSquare,
  Plus,
  RefreshCw,
  ShieldCheck,
  Wrench,
  Zap,
} from 'lucide-react'
import { ChatComposer } from './components/ChatComposer'
import { ChatMessage, type ChatEntry } from './components/ChatMessage'
import {
  ChatApiError,
  fetchPublicServices,
  sendChatMessage,
  type ChatResponse,
  type PublicService,
} from './api/chat'
import {
  clearConversationSession,
  loadConversationSession,
  saveConversationSession,
  type ConversationSession,
} from './lib/conversationSession'
import { OwnerApp } from './owner/OwnerApp'
import serviceBrakeImg from './assets/service-brake.svg'
import serviceDiagnosticsImg from './assets/service-diagnostics.svg'
import serviceEvBatteryImg from './assets/service-ev-battery.svg'
import serviceGeneralImg from './assets/service-general.svg'
import serviceTyreImg from './assets/service-tyre.svg'
import './App.css'

function serviceCardImage(service: PublicService): string {
  const haystack = `${service.service_code} ${service.name}`.toLowerCase()
  if (haystack.includes('battery')) return serviceEvBatteryImg
  if (haystack.includes('brake')) return serviceBrakeImg
  if (haystack.includes('tyre') || haystack.includes('tire')) return serviceTyreImg
  if (haystack.includes('gen') || haystack.includes('servicing')) return serviceGeneralImg
  return serviceDiagnosticsImg
}

type ServiceFilter = 'all' | 'electric' | 'conventional'

function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <Zap size={22} strokeWidth={2.25} />
    </span>
  )
}

function agentLabel(agent: ChatResponse['agent_name']): string | null {
  if (!agent) return null
  const labels: Record<NonNullable<ChatResponse['agent_name']>, string> = {
    faq: 'FAQ Agent',
    service: 'Service Agent',
    enquiry: 'Enquiry Agent',
    booking: 'Booking Agent',
    complaint: 'Complaint Agent',
  }
  return labels[agent]
}

function createAgentEntry(response: ChatResponse): ChatEntry {
  return {
    id: crypto.randomUUID(),
    role: 'assistant',
    content: response.assistant_response,
    agentName: agentLabel(response.agent_name),
    status: response.status,
    requiresMoreInformation: response.requires_more_information,
    bookingAwaitingOwnerApproval: response.booking_awaiting_owner_approval,
    proposalReference: response.proposal_reference,
  }
}

function formatServiceEstimate(minor: number, currency: string): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency,
    }).format(minor / 100)
  } catch {
    return `${currency} ${(minor / 100).toFixed(2)}`
  }
}

function CustomerChatPage() {
  const [session, setSession] = useState<ConversationSession | null>(
    () => loadConversationSession(),
  )
  const [messages, setMessages] = useState<ChatEntry[]>([])
  const [messageText, setMessageText] = useState('')
  const [isSending, setIsSending] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [retryText, setRetryText] = useState<string | null>(null)
  const [storageWarning, setStorageWarning] = useState(false)

  const [services, setServices] = useState<PublicService[]>([])
  const [servicesLoading, setServicesLoading] = useState(true)
  const [servicesError, setServicesError] = useState<string | null>(null)
  const [serviceFilter, setServiceFilter] = useState<ServiceFilter>('all')

  const sendingRef = useRef(false)
  const chatEndRef = useRef<HTMLDivElement | null>(null)
  const chatSectionRef = useRef<HTMLElement | null>(null)

  const retryServices = useCallback(async () => {
    setServicesLoading(true)
    setServicesError(null)
    try {
      setServices(await fetchPublicServices())
    } catch (error) {
      setServicesError(
        error instanceof Error
          ? error.message
          : 'Configured services could not be loaded right now.',
      )
    } finally {
      setServicesLoading(false)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    fetchPublicServices(controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) {
          setServices(items)
          setServicesError(null)
        }
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        setServicesError(
          error instanceof Error
            ? error.message
            : 'Configured services could not be loaded right now.',
        )
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setServicesLoading(false)
        }
      })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [messages, isSending])

  function startNewConversation(preserveDraft = false) {
    const draft = preserveDraft ? messageText : ''
    clearConversationSession()
    setSession(null)
    setMessages([])
    setMessageText(draft)
    setErrorMessage(null)
    setRetryText(null)
    setStorageWarning(false)
  }

  function storeSession(nextSession: ConversationSession) {
    setSession(nextSession)
    setStorageWarning(!saveConversationSession(nextSession))
  }

  function handleApiError(error: unknown, submittedText: string) {
    setRetryText(submittedText)
    if (error instanceof ChatApiError && error.status === 404) {
      clearConversationSession()
      setSession(null)
      setStorageWarning(false)
      setRetryText(null)
      setErrorMessage(
        'This secure conversation could not be verified. Your message was not submitted. Start a new conversation to continue.',
      )
      return
    }

    if (error instanceof ChatApiError) {
      setErrorMessage(error.message)
      return
    }

    setErrorMessage(
      'We could not confirm whether your message was received. Please retry.',
    )
  }

  async function sendMessage(text: string, isStatusCheck = false) {
    const cleanedText = text.trim()
    if (!cleanedText || sendingRef.current) return

    sendingRef.current = true
    setIsSending(true)
    setErrorMessage(null)
    const wasAwaitingApproval = session?.bookingAwaitingOwnerApproval ?? false

    try {
      const response = await sendChatMessage(cleanedText, session)
      if (session && response.conversation_id !== session.conversationId) {
        throw new ChatApiError('invalid_response')
      }

      let nextSession: ConversationSession
      if (session) {
        nextSession = {
          ...session,
          bookingAwaitingOwnerApproval:
            response.booking_awaiting_owner_approval,
        }
      } else {
        if (!response.conversation_token) {
          throw new ChatApiError('invalid_response')
        }
        nextSession = {
          conversationId: response.conversation_id,
          capabilityToken: response.conversation_token,
          bookingAwaitingOwnerApproval:
            response.booking_awaiting_owner_approval,
        }
      }
      storeSession(nextSession)
      setRetryText(null)

      if (wasAwaitingApproval && response.booking_awaiting_owner_approval) {
        setErrorMessage(
          'The booking proposal is still awaiting owner approval. This message was not processed.',
        )
        return
      }

      if (isStatusCheck) {
        setMessages((current) => [...current, createAgentEntry(response)])
      } else {
        setMessages((current) => [
          ...current,
          {
            id: crypto.randomUUID(),
            role: 'user',
            content: cleanedText,
          },
          createAgentEntry(response),
        ])
        setMessageText('')
      }
    } catch (error) {
      handleApiError(error, cleanedText)
    } finally {
      sendingRef.current = false
      setIsSending(false)
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void sendMessage(messageText)
  }

  function handleRetry() {
    if (retryText) void sendMessage(retryText)
  }

  function checkBookingStatus() {
    void sendMessage('Please check the status of my booking proposal.', true)
  }

  function prefillServicePrompt(service: PublicService) {
    if (isAwaitingApproval) return
    setMessageText(
      `I would like details about ${service.name} (${service.service_code}) for my ${service.vehicle_category} vehicle.`,
    )
    chatSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    window.setTimeout(() => {
      const textarea = document.getElementById('chat-message')
      if (textarea instanceof HTMLTextAreaElement) {
        textarea.focus()
      }
    }, 150)
  }

  const isAwaitingApproval = session?.bookingAwaitingOwnerApproval ?? false
  const filteredServices = services.filter((service) =>
    serviceFilter === 'all' ? true : service.vehicle_category === serviceFilter,
  )

  return (
    <div className="site-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>

      <header className="site-header">
        <a className="brand" href="#home" aria-label="VoltCare AI home">
          <BrandMark />
          <span className="brand-copy">
            <strong>VoltCare <span>AI</span></strong>
            <small>EV &amp; Automotive Care</small>
          </span>
        </a>

        <nav className="main-nav" aria-label="Main navigation">
          <a href="#how-it-works">How it works</a>
          <a href="#services">Services</a>
          <a href="#assistant">AI agent</a>
        </nav>

        <button
          className="button button-outline header-action"
          type="button"
          disabled={isSending}
          onClick={() => startNewConversation()}
        >
          New conversation
        </button>
      </header>

      <main id="main-content">
        <section className="hero-section" id="home" aria-labelledby="hero-heading">
          <div className="hero-copy">
            <p className="eyebrow">
              <span className="eyebrow-dot" aria-hidden="true" />
              EV &amp; AUTOMOTIVE SERVICE CARE
            </p>
            <h1 id="hero-heading">
              Better vehicle care starts with a <span>conversation.</span>
            </h1>
            <p className="hero-description">
              Ask about configured services, submit an enquiry or complaint, or
              request a booking. The VoltCare AI agent guides you through every
              detail required.
            </p>
            <div className="hero-actions">
              <a className="button button-primary hero-cta" href="#assistant">
                Chat with VoltCare AI agent
                <ArrowRight size={18} aria-hidden="true" />
              </a>
              <a className="button button-outline hero-secondary" href="#services">
                Browse services
              </a>
            </div>
            <div className="trust-note">
              <span className="trust-icon" aria-hidden="true">
                <ShieldCheck size={20} />
              </span>
              <span>
                Your conversation is protected by a private, tab-scoped access token.
              </span>
            </div>
          </div>

          <aside
            className="journey-card"
            id="how-it-works"
            aria-label="How VoltCare AI agent helps"
          >
            <div className="journey-card-top">
              <span className="journey-icon" aria-hidden="true">
                <CarFront size={20} />
              </span>
              <span className="card-kicker">HERE TO HELP</span>
            </div>
            <h2>Get help with your vehicle</h2>
            <p>
              Ask about services, submit a request, or check a booking. The AI
              agent will ask for any details needed.
            </p>
            <div className="journey-steps">
              <div className="journey-step">
                <span className="step-number">01</span>
                <span>
                  <strong>Choose a request</strong>
                  <small>Services, enquiries, bookings or complaints</small>
                </span>
              </div>
              <div className="step-line" aria-hidden="true" />
              <div className="journey-step">
                <span className="step-number">02</span>
                <span>
                  <strong>Share the details</strong>
                  <small>Only what is needed for your request</small>
                </span>
              </div>
              <div className="step-line" aria-hidden="true" />
              <div className="journey-step">
                <span className="step-number">03</span>
                <span>
                  <strong>Booking? Owner review.</strong>
                  <small>A proposal is not a confirmed appointment</small>
                </span>
              </div>
            </div>
          </aside>
        </section>

        <section
          className="services-section"
          id="services"
          aria-labelledby="services-heading"
        >
          <div className="section-heading">
            <div>
              <p className="eyebrow">CONFIGURED CATALOGUE</p>
              <h2 id="services-heading">Available vehicle services</h2>
              <p className="section-subtitle">
                Live service listings from the configured service catalogue.
              </p>
            </div>

            <div className="service-filters" role="group" aria-label="Filter services by vehicle category">
              <button
                type="button"
                className={`filter-pill ${serviceFilter === 'all' ? 'active' : ''}`}
                aria-pressed={serviceFilter === 'all'}
                onClick={() => setServiceFilter('all')}
              >
                All services
              </button>
              <button
                type="button"
                className={`filter-pill ${serviceFilter === 'electric' ? 'active' : ''}`}
                aria-pressed={serviceFilter === 'electric'}
                onClick={() => setServiceFilter('electric')}
              >
                <BatteryCharging size={18} aria-hidden="true" />
                Electric
              </button>
              <button
                type="button"
                className={`filter-pill ${serviceFilter === 'conventional' ? 'active' : ''}`}
                aria-pressed={serviceFilter === 'conventional'}
                onClick={() => setServiceFilter('conventional')}
              >
                <Wrench size={18} aria-hidden="true" />
                Conventional
              </button>
            </div>
          </div>

          {servicesLoading && (
            <div className="services-state-card" role="status" aria-live="polite">
              <RefreshCw size={20} className="spin-icon" aria-hidden="true" />
              <span>Loading configured services…</span>
            </div>
          )}

          {!servicesLoading && servicesError && (
            <div className="services-state-card services-state-error" role="alert">
              <AlertCircle size={20} aria-hidden="true" />
              <span>{servicesError}</span>
              <button
                className="button button-outline"
                type="button"
                onClick={() => void retryServices()}
              >
                Retry
              </button>
            </div>
          )}

          {!servicesLoading && !servicesError && filteredServices.length === 0 && (
            <div className="services-state-card">
              <p>
                {services.length === 0
                  ? 'No active services are configured right now.'
                  : `No active ${serviceFilter} services are configured right now.`}
              </p>
            </div>
          )}

          {!servicesLoading && !servicesError && filteredServices.length > 0 && (
            <div className="services-grid">
              {filteredServices.map((service) => {
                const isElectric = service.vehicle_category === 'electric'
                return (
                  <article className="service-card" key={service.id}>
                    <div className="service-card-media">
                      <img
                        src={serviceCardImage(service)}
                        alt={`${service.name} (${service.vehicle_category}) illustration`}
                        width={480}
                        height={270}
                        loading="lazy"
                      />
                    </div>
                    <div className="service-card-body">
                      <div className="service-card-meta">
                        <span className={`category-badge category-${isElectric ? 'electric' : 'conventional'}`}>
                          {isElectric ? 'Electric' : 'Conventional'}
                        </span>
                        <span className="service-code">{service.service_code}</span>
                      </div>

                      <h3>{service.name}</h3>
                      <p className="service-description">{service.description}</p>

                      <div className="service-price-row">
                        <strong className="service-price">
                          {formatServiceEstimate(service.estimated_price_minor, service.currency)}
                        </strong>
                        {service.is_sample ? (
                          <span className="estimate-badge estimate-sample">
                            Sample estimate
                          </span>
                        ) : (
                          <span className="estimate-badge estimate-configured">
                            Configured estimate
                          </span>
                        )}
                      </div>

                      <button
                        className="button button-outline service-ask-button"
                        type="button"
                        disabled={isAwaitingApproval}
                        onClick={() => prefillServicePrompt(service)}
                        title={
                          isAwaitingApproval
                            ? 'Complete or check your pending booking proposal before asking about another service.'
                            : undefined
                        }
                      >
                        Ask AI agent about this service
                        <ArrowRight size={16} aria-hidden="true" />
                      </button>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </section>

        <section
          className="assistant-section"
          id="assistant"
          ref={chatSectionRef}
          aria-labelledby="ai-agent-heading"
        >
          <div className="section-heading">
            <div>
              <p className="eyebrow">YOUR VOLTCARE AI AGENT</p>
              <h2 id="ai-agent-heading">How can we help today?</h2>
            </div>
            <span className="section-caption">No account needed</span>
          </div>

          <section className="chat-panel" aria-label="Customer AI agent chat">
            <div className="chat-header">
              <div className="assistant-identity">
                <span className="assistant-avatar"><BrandMark /></span>
                <span>
                  <strong>VoltCare AI</strong>
                  <small>
                    {isAwaitingApproval
                      ? 'Booking awaiting owner approval'
                      : session
                        ? 'Secure conversation active'
                        : 'Customer service AI agent'}
                  </small>
                </span>
              </div>
              <button
                className="button button-text new-chat-button"
                type="button"
                disabled={isSending}
                onClick={() => startNewConversation()}
              >
                <Plus size={18} aria-hidden="true" />
                New conversation
              </button>
            </div>

            <div className="chat-transcript" aria-live="polite" aria-relevant="additions text">
              {messages.length === 0 && (
                <div className="chat-empty-state">
                  <span className="empty-icon" aria-hidden="true">
                    <MessageSquare size={28} />
                  </span>
                  <h3>{session ? 'Welcome back' : 'VoltCare AI Customer Support'}</h3>
                  <p>
                    {session
                      ? 'Your secure conversation is ready. Send a message to continue; previous message text is not stored in this browser.'
                      : 'Ask about configured services and pricing, submit an enquiry, request a booking proposal, or file a complaint. Choose a starter question below or write your own.'}
                  </p>
                  {!isAwaitingApproval && (
                    <div className="suggestion-list" aria-label="Starter questions">
                      <button
                        className="suggestion-button"
                        type="button"
                        disabled={isSending}
                        onClick={() => void sendMessage('What services do you offer?')}
                      >
                        What services do you offer?
                      </button>
                      <button
                        className="suggestion-button"
                        type="button"
                        disabled={isSending}
                        onClick={() => void sendMessage('What are your EV maintenance services?')}
                      >
                        What are your EV maintenance services?
                      </button>
                      <button
                        className="suggestion-button"
                        type="button"
                        disabled={isSending}
                        onClick={() => void sendMessage('How much does a service cost?')}
                      >
                        How much does a service cost?
                      </button>
                      <button
                        className="suggestion-button"
                        type="button"
                        disabled={isSending}
                        onClick={() => void sendMessage('I want to make an enquiry.')}
                      >
                        I want to make an enquiry.
                      </button>
                      <button
                        className="suggestion-button"
                        type="button"
                        disabled={isSending}
                        onClick={() => void sendMessage('I want to book an appointment.')}
                      >
                        I want to book an appointment.
                      </button>
                      <button
                        className="suggestion-button"
                        type="button"
                        disabled={isSending}
                        onClick={() => void sendMessage('I have a complaint.')}
                      >
                        I have a complaint.
                      </button>
                    </div>
                  )}
                </div>
              )}
              {messages.map((message) => (
                <ChatMessage key={message.id} message={message} />
              ))}
              {messages.length > 0 && !isAwaitingApproval && !isSending && (() => {
                const lastAgent = [...messages].reverse().find((m) => m.role === 'assistant')
                const followUps =
                  lastAgent?.agentName === 'Service Agent'
                    ? ['I want to book an appointment.', 'I want to make an enquiry.']
                    : lastAgent?.agentName === 'Enquiry Agent' || lastAgent?.agentName === 'Complaint Agent'
                      ? ['What is my status?', 'What services do you offer?']
                      : ['What services do you offer?']
                return (
                  <div className="followup-suggestions" aria-label="Suggested follow-ups">
                    {followUps.map((prompt) => (
                      <button
                        key={prompt}
                        type="button"
                        className="suggestion-button"
                        onClick={() => void sendMessage(prompt)}
                      >
                        {prompt}
                      </button>
                    ))}
                  </div>
                )
              })()}
              {isSending && (
                <div className="message-row assistant-row" role="status" aria-label="Routing request to VoltCare AI agent">
                  <span className="message-avatar"><BrandMark /></span>
                  <div className="typing-bubble">
                    <span /><span /><span />
                    <small className="typing-label">Processing request…</small>
                  </div>
                </div>
              )}
              <div ref={chatEndRef} />
            </div>

            {errorMessage && (
              <div className="chat-alert" role="alert">
                <span className="alert-icon" aria-hidden="true">
                  <AlertCircle size={18} />
                </span>
                <p>{errorMessage}</p>
                {retryText && !isAwaitingApproval && (
                  <button className="button button-text alert-action" type="button" onClick={handleRetry} disabled={isSending}>
                    Retry
                  </button>
                )}
                {!session && errorMessage.includes('Start a new conversation') && (
                  <button
                    className="button button-text alert-action"
                    type="button"
                    onClick={() => startNewConversation(true)}
                  >
                    Start new conversation
                  </button>
                )}
                {isAwaitingApproval && (
                  <button className="button button-text alert-action" type="button" onClick={checkBookingStatus} disabled={isSending}>
                    Check status
                  </button>
                )}
              </div>
            )}

            {storageWarning && (
              <p className="storage-warning" role="status">
                This tab cannot save your secure conversation session. Keep this tab open to continue.
              </p>
            )}

            <ChatComposer
              value={messageText}
              isSending={isSending}
              isAwaitingApproval={isAwaitingApproval}
              onChange={setMessageText}
              onSubmit={handleSubmit}
              onCheckStatus={checkBookingStatus}
            />
          </section>
        </section>
      </main>

      <footer className="site-footer">
        <a className="footer-brand" href="#home">
          <BrandMark />
          <strong>VoltCare AI</strong>
        </a>
        <div className="footer-links">
          <a href="#services">Services</a>
          <a href="#assistant">AI agent</a>
          <a href="/owner">Owner portal</a>
        </div>
      </footer>
    </div>
  )
}

function App() {
  const isOwnerRoute =
    window.location.pathname === '/owner' ||
    window.location.pathname.startsWith('/owner/')
  useEffect(() => {
    document.title = isOwnerRoute
      ? 'VoltCare AI | Owner Dashboard'
      : 'VoltCare AI | Customer Support'
  }, [isOwnerRoute])
  return isOwnerRoute ? <OwnerApp /> : <CustomerChatPage />
}

export default App
