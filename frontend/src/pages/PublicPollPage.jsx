import { useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { publicApi } from '../api/publicClient.js'
import { IconCheck, IconChevronDown, IconQuestionMark, IconUsers, IconX } from '@tabler/icons-react'

const STATUTS = [
  { value: 'yes', label: 'Dispo', icon: IconCheck, color: 'var(--green)', soft: 'var(--green-soft)' },
  { value: 'maybe', label: 'Peut-être', icon: IconQuestionMark, color: 'var(--amber)', soft: 'var(--amber-soft)' },
  { value: 'no', label: 'Pas dispo', icon: IconX, color: 'var(--red)', soft: 'var(--red-soft)' },
]

const PAGE_WIDTH = 760
const NOM_KEY = 'salope_dispo_nom'
// Réponses envoyées, mémorisées par événement (le token identifie l'événement)
const reponsesKey = (token) => `salope_dispo_reponses_${token}`
const STATUT_VALUES = STATUTS.map((s) => s.value)

/** Lit les réponses mémorisées et ne garde que celles des créneaux encore existants. */
const lireReponsesMemorisees = (token, slots) => {
  try {
    const stockees = JSON.parse(localStorage.getItem(reponsesKey(token)) || 'null')
    if (!stockees || typeof stockees !== 'object') return {}
    // Les clés JSON sont des strings, les slot.id des nombres : on réindexe par slot.id
    return Object.fromEntries(
      slots
        .filter((s) => STATUT_VALUES.includes(stockees[String(s.id)]))
        .map((s) => [s.id, stockees[String(s.id)]])
    )
  } catch {
    return {} // stockage indisponible ou valeur corrompue
  }
}

const CLOSED_MESSAGES = {
  closed: 'Les inscriptions sont fermées pour cet événement.',
  deadline: 'La date limite d’inscription est passée.',
}

/**
 * Page publique (sans compte) : un membre saisit son prénom + nom et coche
 * sa disponibilité par créneau. Re-soumettre avec le même nom écrase les
 * réponses précédentes.
 */
export default function PublicPollPage() {
  const { token } = useParams()
  const [poll, setPoll] = useState(null)
  const [loading, setLoading] = useState(true)
  const [notFound, setNotFound] = useState(false)
  // Nom mémorisé sur l'appareil pour ne pas le retaper au prochain lien
  const [nom, setNom] = useState(() => {
    try { return localStorage.getItem(NOM_KEY) || '' } catch { return '' }
  })
  const [reponses, setReponses] = useState({}) // {creneau_id: 'yes'|'maybe'|'no'}
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null) // null | 'matched' | 'pending'
  const [prerempli, setPrerempli] = useState(false)
  const [deplies, setDeplies] = useState(new Set()) // créneaux dont la liste des réponses est dépliée

  useEffect(() => {
    publicApi
      .getPoll(token)
      .then(setPoll)
      .catch(() => setNotFound(true))
      .finally(() => setLoading(false))
  }, [token])

  // Re-coche les réponses envoyées depuis cet appareil, au chargement du sondage
  useEffect(() => {
    if (!poll) return
    // Ne pas écraser une saisie déjà commencée
    if (Object.keys(reponses).length > 0) return
    const memorisees = lireReponsesMemorisees(token, poll.slots)
    if (Object.keys(memorisees).length === 0) return
    setReponses(memorisees)
    setPrerempli(true)
  }, [poll]) // eslint-disable-line react-hooks/exhaustive-deps

  const eventDate = useMemo(() => {
    if (!poll) return ''
    return new Date(poll.event_date).toLocaleDateString('fr-FR', {
      weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
    })
  }, [poll])

  // Qui a déjà répondu quoi, par créneau : {creneau_id: {yes: [noms], maybe: [...], no: [...]}}
  const dejaRepondu = useMemo(() => {
    const parSlot = {}
    for (const p of poll?.participants ?? []) {
      for (const r of p.reponses) {
        const g = (parSlot[r.creneau_id] ??= { yes: [], maybe: [], no: [] })
        g[r.statut]?.push(p.nom)
      }
    }
    return parSlot
  }, [poll])

  const fmtHour = (iso) =>
    new Date(iso).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit', hour12: false })

  const setAll = (statut) =>
    setReponses(Object.fromEntries(poll.slots.map((s) => [s.id, statut])))

  // Aucune réponse présélectionnée : chaque créneau doit être renseigné
  const nbSansReponse = poll ? poll.slots.filter((s) => !reponses[s.id]).length : 0
  const cannotSubmit = !poll?.ouvert || !nom.trim() || nbSansReponse > 0 || busy

  const handleSubmit = async (e) => {
    e.preventDefault()
    if (cannotSubmit) return
    setBusy(true)
    setError('')
    try {
      const payload = {
        nom: nom.trim(),
        reponses: poll.slots.map((s) => ({ creneau_id: s.id, statut: reponses[s.id] })),
      }
      const res = await publicApi.submit(token, payload)
      try { localStorage.setItem(NOM_KEY, payload.nom) } catch { /* stockage indisponible */ }
      const reponsesEnvoyees = Object.fromEntries(payload.reponses.map((r) => [r.creneau_id, r.statut]))
      try { localStorage.setItem(reponsesKey(token), JSON.stringify(reponsesEnvoyees)) } catch { /* stockage indisponible */ }
      setPrerempli(false)
      setResult(res.status)
    } catch (err) {
      const status = err.response?.status
      if (status === 403 || status === 410) {
        setError(CLOSED_MESSAGES[status === 410 ? 'deadline' : 'closed'])
      } else {
        setError(err.response?.data?.detail || 'Une erreur est survenue, réessayez.')
      }
    } finally {
      setBusy(false)
    }
  }

  const page = (children) => (
    <div className="poll-page" style={{ height: '100dvh', background: 'var(--bg-base)', display: 'flex', justifyContent: 'center', padding: '24px 16px' }}>
      <div style={{ width: '100%', maxWidth: PAGE_WIDTH, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
        <div className="poll-brand" style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20, flexShrink: 0 }}>
          <img src="/lateb_logo.svg" alt="LATEB" style={{ width: 42, height: 42, flexShrink: 0 }} />
          <span style={{ fontSize: 15, fontWeight: 500, color: 'var(--text-primary)' }}>S.A.L.O.P.E</span>
        </div>
        {children}
      </div>
    </div>
  )

  if (loading) {
    return page(<p style={{ fontSize: 13, color: 'var(--text-muted)' }}>Chargement…</p>)
  }

  if (notFound) {
    return page(
      <div className="poll-card" style={cardStyle}>
        <h1 style={titleStyle}>Sondage introuvable</h1>
        <p style={mutedStyle}>Ce lien d'inscription n'existe pas ou a été désactivé.</p>
      </div>
    )
  }

  if (result) {
    return page(
      <div style={cardStyle}>
        <h1 style={titleStyle}>
          {result === 'matched' ? 'Disponibilités enregistrées ✓' : 'Réponse envoyée ✓'}
        </h1>
        <p style={{ ...mutedStyle, marginBottom: 16 }}>
          {result === 'matched'
            ? 'Merci ! Tes disponibilités ont bien été prises en compte.'
            : 'Ton nom n’a pas été reconnu automatiquement : ta réponse sera validée par le bureau, rien d’autre à faire.'}
        </p>
        <button
          onClick={() => setResult(null)}
          style={{ ...primaryBtnStyle, background: 'var(--bg-high)', color: 'var(--text-secondary)', border: '1px solid var(--border)' }}
        >
          Modifier mes réponses
        </button>
      </div>
    )
  }

  return page(
    <div className="poll-card" style={{ ...cardStyle, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <h1 className="poll-title" style={titleStyle}>{poll.event_nom}</h1>
      <p className="poll-date" style={{ ...mutedStyle, marginBottom: 18, textTransform: 'capitalize' }}>{eventDate}</p>

      {!poll.ouvert && (
        <div style={bannerStyle}>{CLOSED_MESSAGES[poll.raison_fermeture] || CLOSED_MESSAGES.closed}</div>
      )}

      <form className="poll-form" onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 20, minHeight: 0 }}>
        <div>
          <label style={labelStyle}>Prénom Nom</label>
          <input
            type="text"
            value={nom}
            onChange={(e) => setNom(e.target.value)}
            required
            maxLength={100}
            disabled={!poll.ouvert}
            placeholder="Camille Dupont"
            style={inputStyle}
          />
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', minHeight: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 10 }}>
            <label className="poll-dispos-label" style={{ ...labelStyle, marginBottom: 0 }}>Mes disponibilités</label>
            <div className="poll-setall" style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
              {[
                { value: 'yes', label: 'Dispo partout' },
                { value: 'no', label: 'Pas dispo partout' },
              ].map(({ value, label }) => (
                <button
                  key={value}
                  type="button"
                  disabled={!poll.ouvert}
                  onClick={() => setAll(value)}
                  style={{
                    padding: '6px 10px', fontSize: 12.5, borderRadius: 'var(--radius-sm)',
                    fontFamily: "'DM Sans', sans-serif",
                    cursor: poll.ouvert ? 'pointer' : 'not-allowed',
                    background: 'transparent',
                    color: 'var(--text-secondary)',
                    border: '1px solid var(--border)',
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          {prerempli && (
            <p style={{ fontSize: 13, color: 'var(--text-muted)', marginBottom: 10 }}>
              Tes réponses précédentes ont été pré-remplies depuis cet appareil.
            </p>
          )}
          {/* Seule zone qui défile ; le padding laisse voir le contour de focus */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, overflowY: 'auto', minHeight: 0, padding: 2, paddingRight: 6, margin: -2 }}>
            {poll.slots.map((slot) => {
              const groupes = dejaRepondu[slot.id]
              const total = groupes ? groupes.yes.length + groupes.maybe.length + groupes.no.length : 0
              const ouvert = deplies.has(slot.id)
              const choix = STATUTS.find((s) => s.value === reponses[slot.id])
              const basculer = () => total > 0 && setDeplies((d) => {
                const n = new Set(d)
                n.has(slot.id) ? n.delete(slot.id) : n.add(slot.id)
                return n
              })
              return (
                <div
                  key={slot.id}
                  className="poll-slot"
                  onClick={basculer}
                  onKeyDown={(e) => {
                    if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return
                    e.preventDefault()
                    basculer()
                  }}
                  tabIndex={total > 0 ? 0 : undefined}
                  aria-expanded={total > 0 ? ouvert : undefined}
                  style={{
                    display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '12px 20px',
                    background: 'var(--bg-elevated)', border: '1px solid var(--border)',
                    // Liseré gauche à la couleur de la réponse choisie : on voit d'un coup d'œil ce qui reste
                    borderLeft: `3px solid ${choix ? choix.color : 'var(--border-mid)'}`,
                    borderRadius: 'var(--radius-md)', padding: '14px 16px',
                    cursor: total > 0 ? 'pointer' : 'default',
                  }}
                >
                  <div style={{ flex: '1 1 200px', display: 'flex', alignItems: 'center', gap: 12 }}>
                    <div className="poll-time" style={{ fontSize: 16, fontWeight: 600, color: 'var(--text-primary)', fontVariantNumeric: 'tabular-nums' }}>
                      {fmtHour(slot.heure_debut)} – {fmtHour(slot.heure_fin)}
                    </div>
                    {total > 0 && (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginLeft: 'auto' }}>
                        {/* Réponses déjà données, empilées comme sur Strawpoll */}
                        <IconUsers size={16} stroke={1.75} color="var(--text-muted)" />
                        <div className="poll-stats" style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                          {STATUTS.map(({ value, label, icon: Icon, color }) => (
                            <span key={value} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11.5, lineHeight: 1.2, color: 'var(--text-secondary)', fontVariantNumeric: 'tabular-nums' }}>
                              <Icon size={12} stroke={2.25} color={color} aria-label={label} />
                              {groupes[value].length}
                            </span>
                          ))}
                        </div>
                        <IconChevronDown
                          size={14} stroke={2} color="var(--text-muted)"
                          style={{ transform: ouvert ? 'rotate(180deg)' : 'none', transition: 'transform 150ms ease', flexShrink: 0 }}
                        />
                      </div>
                    )}
                  </div>
                  <div className="poll-choices" onClick={(e) => e.stopPropagation()} style={{ flex: '1 1 360px', display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6 }}>
                    {STATUTS.map(({ value, label, icon: Icon, color, soft }) => {
                      const active = reponses[slot.id] === value
                      return (
                        <button
                          key={value}
                          type="button"
                          disabled={!poll.ouvert}
                          onClick={() => setReponses((r) => ({ ...r, [slot.id]: value }))}
                          aria-pressed={active}
                          style={{
                            display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 5,
                            padding: '9px 8px', fontSize: 13.5, borderRadius: 'var(--radius-sm)',
                            fontFamily: "'DM Sans', sans-serif", fontWeight: active ? 600 : 400,
                            cursor: poll.ouvert ? 'pointer' : 'not-allowed',
                            background: active ? soft : 'transparent',
                            color: active ? color : 'var(--text-muted)',
                            border: `1px solid ${active ? color : 'var(--border)'}`,
                            transition: 'all 100ms ease',
                          }}
                        >
                          <Icon size={14} stroke={2} />
                          {label}
                        </button>
                      )
                    })}
                  </div>
                  {ouvert && (
                    <div style={{
                      flexBasis: '100%', display: 'flex', flexDirection: 'column', gap: 10,
                      borderTop: '1px solid var(--border)', paddingTop: 12,
                    }}>
                      {STATUTS.filter(({ value }) => groupes[value].length > 0).map(({ value, label, color, soft }) => (
                        <div key={value}>
                          <div style={{ fontSize: 12.5, fontWeight: 600, color, marginBottom: 6 }}>
                            {label} ({groupes[value].length})
                          </div>
                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                            {groupes[value].map((n) => (
                              <span key={n} style={{
                                fontSize: 13, padding: '3px 10px', borderRadius: 999,
                                background: soft, color: 'var(--text-primary)',
                              }}>
                                {n}
                              </span>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>

        {error && (
          <div style={{ background: 'var(--red-soft)', border: '1px solid rgba(240, 82, 82, 0.2)', borderRadius: 'var(--radius-sm)', padding: '8px 12px', fontSize: 12, color: 'var(--red)' }}>
            {error}
          </div>
        )}

        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {poll.ouvert && nbSansReponse > 0 && (
            <p style={{ fontSize: 13, color: 'var(--text-muted)', textAlign: 'center' }}>
              {nbSansReponse === poll.slots.length
                ? 'Indique ta disponibilité pour chaque créneau.'
                : `Encore ${nbSansReponse} créneau${nbSansReponse > 1 ? 'x' : ''} sans réponse.`}
            </p>
          )}
          <button
            type="submit"
            disabled={cannotSubmit}
            style={{
              ...primaryBtnStyle,
              cursor: cannotSubmit ? 'not-allowed' : 'pointer',
              opacity: cannotSubmit ? 0.55 : 1,
            }}
          >
            {busy ? 'Envoi…' : 'Envoyer mes disponibilités'}
          </button>
          <p className="poll-note" style={{ fontSize: 12, color: 'var(--text-muted)', textAlign: 'center' }}>
            Déjà répondu ? Re-soumettre avec le même nom remplace tes réponses.
          </p>
        </div>
      </form>
    </div>
  )
}

const cardStyle = {
  background: 'var(--bg-surface)',
  border: '1px solid var(--border)',
  borderRadius: 'var(--radius-lg)',
  padding: '32px 28px',
}

const titleStyle = {
  fontSize: 22,
  fontWeight: 600,
  color: 'var(--text-primary)',
  marginBottom: 4,
}

const mutedStyle = { fontSize: 13, color: 'var(--text-muted)' }

const bannerStyle = {
  background: 'var(--amber-soft)',
  border: '1px solid var(--amber)',
  borderRadius: 'var(--radius-sm)',
  padding: '10px 12px',
  fontSize: 12.5,
  color: 'var(--amber)',
  marginBottom: 16,
}

const labelStyle = {
  display: 'block',
  fontSize: 11,
  color: 'var(--text-muted)',
  fontFamily: 'DM Mono, monospace',
  textTransform: 'uppercase',
  letterSpacing: '0.05em',
  marginBottom: 6,
}

const inputStyle = {
  width: '100%',
  background: 'var(--bg-elevated)',
  border: '1px solid var(--border-mid)',
  borderRadius: 'var(--radius-sm)',
  padding: '10px 12px',
  fontSize: 15,
  color: 'var(--text-primary)',
  outline: 'none',
  fontFamily: "'DM Sans', sans-serif",
}

const primaryBtnStyle = {
  background: 'var(--accent)',
  color: '#fff',
  border: 'none',
  borderRadius: 'var(--radius-sm)',
  padding: '12px 16px',
  fontSize: 14,
  fontWeight: 500,
  fontFamily: "'DM Sans', sans-serif",
  transition: 'background 120ms ease',
}
