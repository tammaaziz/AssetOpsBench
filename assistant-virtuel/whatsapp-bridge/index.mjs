// Pont WhatsApp : connecte TON compte WhatsApp (comme WhatsApp Web) et relaie les messages
// entre toi et l'assistante.
//
// Mode par défaut : tu parles à l'assistante dans la discussion « Moi » (message à toi-même).
// Mode alternatif : si OWNER_NUMBER est défini, le pont tourne sur un 2e numéro et seul
// OWNER_NUMBER peut lui parler.
//
// ⚠️ Bibliothèque non officielle (Baileys) : WhatsApp peut suspendre un numéro qui l'utilise.
// Reste sur un usage personnel et modéré.

import http from 'node:http'
import { timingSafeEqual } from 'node:crypto'
import makeWASocket, {
  DisconnectReason,
  areJidsSameUser,
  extractMessageContent,
  jidNormalizedUser,
  useMultiFileAuthState,
} from 'baileys'
import pino from 'pino'
import qrcode from 'qrcode-terminal'

const PORT = Number(process.env.BRIDGE_PORT || 3001)
const TOKEN = process.env.BRIDGE_TOKEN || ''
const CORE_URL = (process.env.CORE_URL || 'http://localhost:8000').replace(/\/$/, '')
const AUTH_DIR = process.env.AUTH_DIR || './auth'
const OWNER_NUMBER = (process.env.OWNER_NUMBER || '').replace(/\D/g, '')
const BOT_PREFIX = '🤖'

if (!TOKEN || TOKEN === 'change-moi') {
  console.error('Définis BRIDGE_TOKEN (même valeur que dans le .env du cœur).')
  process.exit(1)
}

const logger = pino({ level: process.env.LOG_LEVEL || 'warn' })
const startedAt = Math.floor(Date.now() / 1000)
const sentIds = new Set() // messages envoyés par le pont, à ne pas retraiter
let sock = null
let ready = false

const ownerJid = () => {
  if (OWNER_NUMBER) return `${OWNER_NUMBER}@s.whatsapp.net`
  const me = sock?.user
  return me ? jidNormalizedUser(me.phoneNumber || me.id) : null
}

const isFromOwner = (msg) => {
  const k = msg.key
  const candidates = [k.remoteJid, k.remoteJidAlt].filter(Boolean)
  if (OWNER_NUMBER) {
    return !k.fromMe && candidates.some((j) => areJidsSameUser(j, ownerJid()))
  }
  // Mode « message à moi-même » : discussion avec son propre numéro ou LID.
  const me = sock?.user
  if (!k.fromMe || !me) return false
  const mine = [me.id, me.lid, me.phoneNumber].filter(Boolean)
  return candidates.some((j) => mine.some((m) => areJidsSameUser(jidNormalizedUser(j), jidNormalizedUser(m))))
}

const textOf = (msg) => {
  const c = extractMessageContent(msg.message)
  return c?.conversation || c?.extendedTextMessage?.text || ''
}

async function forward(text) {
  const res = await fetch(`${CORE_URL}/whatsapp/incoming`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Bridge-Token': TOKEN },
    body: JSON.stringify({ text }),
  })
  if (!res.ok) logger.error({ status: res.status }, 'le cœur a refusé le message')
}

async function connect() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR)
  sock = makeWASocket({ auth: state, logger, markOnlineOnConnect: false })
  sock.ev.on('creds.update', saveCreds)

  sock.ev.on('connection.update', ({ connection, lastDisconnect, qr }) => {
    if (qr) {
      console.log('\nScanne ce QR code avec WhatsApp > Appareils connectés > Connecter un appareil :\n')
      qrcode.generate(qr, { small: true })
    }
    if (connection === 'open') {
      ready = true
      console.log(`✅ WhatsApp connecté (${sock.user?.id}). Discussion avec l'assistante : ${ownerJid()}`)
    }
    if (connection === 'close') {
      ready = false
      const code = lastDisconnect?.error?.output?.statusCode
      if (code === DisconnectReason.loggedOut) {
        console.error('Session déconnectée depuis le téléphone : supprime le dossier auth/ et relance pour rescanner.')
        process.exit(1)
      }
      console.log(`Connexion fermée (code ${code}), reconnexion dans 5 s…`)
      setTimeout(() => connect().catch((e) => logger.error(e)), 5000)
    }
  })

  sock.ev.on('messages.upsert', async ({ messages }) => {
    for (const msg of messages) {
      try {
        if (!msg.message || sentIds.has(msg.key.id)) continue
        if (Number(msg.messageTimestamp || 0) < startedAt - 5) continue // historique : ignoré
        if (!isFromOwner(msg)) continue
        const text = textOf(msg).trim()
        if (!text || text.startsWith(BOT_PREFIX)) continue
        await forward(text)
      } catch (err) {
        logger.error(err, 'transfert impossible')
      }
    }
  })
}

function authorized(req) {
  const got = Buffer.from(String(req.headers['x-bridge-token'] || ''))
  const want = Buffer.from(TOKEN)
  return got.length === want.length && timingSafeEqual(got, want)
}

http
  .createServer(async (req, res) => {
    const reply = (code, obj) => {
      res.writeHead(code, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify(obj))
    }
    if (req.method === 'GET' && req.url === '/health') return reply(200, { ok: true, ready })
    if (req.method !== 'POST' || req.url !== '/send') return reply(404, { error: 'introuvable' })
    if (!authorized(req)) return reply(401, { error: 'jeton invalide' })
    if (!ready) return reply(503, { error: 'WhatsApp pas encore connecté' })
    let body = ''
    for await (const chunk of req) body += chunk
    try {
      const { text } = JSON.parse(body)
      if (!text) return reply(400, { error: 'texte manquant' })
      const sent = await sock.sendMessage(ownerJid(), { text })
      if (sent?.key?.id) {
        sentIds.add(sent.key.id)
        if (sentIds.size > 1000) sentIds.delete(sentIds.values().next().value)
      }
      reply(200, { ok: true })
    } catch (err) {
      logger.error(err, 'envoi impossible')
      reply(500, { error: String(err) })
    }
  })
  .listen(PORT, () => console.log(`Pont WhatsApp à l'écoute sur le port ${PORT}`))

connect().catch((err) => {
  logger.error(err)
  process.exit(1)
})
