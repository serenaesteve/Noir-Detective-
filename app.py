from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit, join_room
import requests, random, threading, time, uuid

app = Flask(__name__)
app.secret_key = 'noir_world_2024'
socketio = SocketIO(app, cors_allowed_origins='*', async_mode='threading')

# ── SPAWN POINTS ─────────────────────────────────────────────────────────────
DETECTIVE_SPAWNS = [
    {'x': 120, 'y': 300}, {'x': 160, 'y': 300},
    {'x': 200, 'y': 300}, {'x': 240, 'y': 300},
]
SUSPECT_SPAWNS = {
    'victor':   {'x': 520, 'y': 280, 'name': 'Víctor',   'color': '#8b4513'},
    'madame':   {'x': 720, 'y': 220, 'name': 'Madame',   'color': '#8b1a5a'},
    'petit':    {'x': 900, 'y': 310, 'name': 'Petit',    'color': '#1a4a8b'},
}
CULPRIT = 'madame'

SUSPECT_BACKSTORY = {
    'victor': "Soy Víctor, el camarero. Estoy nervioso porque robé dinero de la caja, pero no el diamante. Tengo deudas de juego enormes. Intento parecer inocente aunque tengo miedo de que lo descubran.",
    'madame': "Soy Madame Rousseau. YO robé el diamante — lo cambié por una copia perfecta. Debo actuar con total frialdad y desviar sospechas hacia el camarero. Nunca confiesan, jamás.",
    'petit':  "Soy el señor Petit. Soy cómplice de Madame — la distraje al propietario. Hablo demasiado para ponerme nervioso. Debo proteger a Madame a toda costa.",
}

# ── STATE ─────────────────────────────────────────────────────────────────────
players = {}   # sid -> {x,y,name,role,sprite_key,color}
chat_log = []  # últimos mensajes globales

def broadcast_players():
    socketio.emit('players_update', list(players.values()))

def broadcast_chat(msg):
    chat_log.append(msg)
    if len(chat_log) > 60:
        chat_log.pop(0)
    socketio.emit('chat_msg', msg)

# ── AI SUSPECT RESPONSE ───────────────────────────────────────────────────────
def ai_respond(suspect_key, detective_name, question):
    backstory = SUSPECT_BACKSTORY.get(suspect_key, '')
    spawn = SUSPECT_SPAWNS[suspect_key]
    system = f"""Eres {spawn['name']}, sospechoso en un caso de robo de diamante en el Café Noir.
Tu historia secreta: {backstory}
{'Eres el culpable real. Miente con frialdad absoluta.' if suspect_key == CULPRIT else 'Eres inocente del robo principal pero tienes secretos menores.'}
Responde en español, tono noir años 40, máximo 2-3 frases tensas. Primera persona. Sin romper personaje."""

    try:
        r = requests.post('http://localhost:11434/api/chat', json={
            'model': 'llama3',
            'messages': [
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': f"{detective_name} te pregunta: {question}"}
            ],
            'stream': False
        }, timeout=25)
        reply = r.json()['message']['content']
    except:
        fallbacks = [
            "No sé de qué me hablas, detective.",
            "*te mira fijamente sin responder*",
            "Tiene usted mucha imaginación.",
        ]
        reply = random.choice(fallbacks)

    broadcast_chat({
        'type': 'suspect',
        'sender': spawn['name'],
        'text': reply,
        'color': spawn['color']
    })

# ── ROUTES ────────────────────────────────────────────────────────────────────
@app.route('/')
def index():
    return render_template('index.html')

# ── SOCKET EVENTS ─────────────────────────────────────────────────────────────
@socketio.on('join')
def on_join(data):
    sid = request.sid
    role = data.get('role', 'detective')
    name = data.get('name', 'Anónimo')[:16]
    sprite_key = data.get('sprite', 'det1')

    if role == 'detective':
        sp = DETECTIVE_SPAWNS[len([p for p in players.values() if p['role']=='detective']) % len(DETECTIVE_SPAWNS)]
        color = '#c9963a'
    else:
        # suspect: pick an unclaimed suspect slot
        taken = [p.get('suspect_key') for p in players.values() if p['role']=='suspect']
        available = [k for k in SUSPECT_SPAWNS if k not in taken]
        if not available:
            emit('error', {'msg': 'No hay roles de sospechoso disponibles'})
            return
        sk = available[0]
        sp = SUSPECT_SPAWNS[sk].copy()
        color = SUSPECT_SPAWNS[sk]['color']
        sprite_key = sk

    players[sid] = {
        'sid': sid,
        'name': name,
        'role': role,
        'sprite_key': sprite_key,
        'color': color,
        'x': sp['x'],
        'y': sp['y'],
        'suspect_key': sprite_key if role == 'suspect' else None,
        'facing': 'right'
    }

    emit('init', {
        'sid': sid,
        'you': players[sid],
        'players': list(players.values()),
        'chat': chat_log,
        'suspects': SUSPECT_SPAWNS,
        'culprit_hint': None  # detectives don't know yet
    })

    broadcast_chat({'type':'system','text': f"{'🔍' if role=='detective' else '🎭'} {name} ha entrado.",'color':'#5a4d3f'})
    broadcast_players()

@socketio.on('move')
def on_move(data):
    sid = request.sid
    if sid not in players:
        return
    players[sid]['x'] = max(0, min(1200, data.get('x', players[sid]['x'])))
    players[sid]['y'] = max(180, min(370, data.get('y', players[sid]['y'])))
    players[sid]['facing'] = data.get('facing', 'right')
    # Broadcast only position update (lightweight)
    socketio.emit('player_moved', {
        'sid': sid,
        'x': players[sid]['x'],
        'y': players[sid]['y'],
        'facing': players[sid]['facing']
    })

@socketio.on('interrogate')
def on_interrogate(data):
    sid = request.sid
    if sid not in players or players[sid]['role'] != 'detective':
        return
    suspect_key = data.get('suspect_key')
    question = data.get('question', '').strip()[:200]
    if not question or suspect_key not in SUSPECT_SPAWNS:
        return
    detective_name = players[sid]['name']
    broadcast_chat({
        'type': 'detective',
        'sender': detective_name,
        'text': question,
        'color': '#c9963a'
    })
    # Check if a human is playing this suspect
    human_suspect = next((p for p in players.values()
                         if p['role']=='suspect' and p.get('suspect_key')==suspect_key), None)
    if human_suspect:
        # Notify that human suspect to answer
        socketio.emit('you_are_questioned', {
            'detective_name': detective_name,
            'question': question
        }, room=human_suspect['sid'])
    else:
        # AI responds
        threading.Thread(target=ai_respond, args=(suspect_key, detective_name, question), daemon=True).start()

@socketio.on('suspect_answer')
def on_suspect_answer(data):
    sid = request.sid
    if sid not in players or players[sid]['role'] != 'suspect':
        return
    text = data.get('text', '').strip()[:200]
    if not text:
        return
    p = players[sid]
    sk = p.get('suspect_key')
    color = SUSPECT_SPAWNS.get(sk, {}).get('color', '#fff') if sk else '#fff'
    broadcast_chat({
        'type': 'suspect',
        'sender': p['name'],
        'text': text,
        'color': color
    })

@socketio.on('accuse')
def on_accuse(data):
    sid = request.sid
    if sid not in players or players[sid]['role'] != 'detective':
        return
    accused = data.get('suspect_key')
    detective = players[sid]['name']
    correct = accused == CULPRIT
    culprit_data = SUSPECT_SPAWNS[CULPRIT]
    broadcast_chat({
        'type': 'system',
        'text': f"⚖ {detective} acusa a {SUSPECT_SPAWNS.get(accused,{}).get('name','?')}... {'✅ ¡CORRECTO! El culpable era ' + culprit_data['name'] + '.' if correct else '❌ Error. El culpable real era ' + culprit_data['name'] + '.'}",
        'color': '#c9963a' if correct else '#c0392b'
    })
    socketio.emit('case_result', {'correct': correct, 'culprit': CULPRIT, 'culprit_name': culprit_data['name']})

@socketio.on('disconnect')
def on_disconnect():
    sid = request.sid
    if sid in players:
        name = players[sid]['name']
        del players[sid]
        broadcast_chat({'type':'system','text':f"{name} ha salido.",'color':'#3a3028'})
        broadcast_players()

if __name__ == '__main__':
    socketio.run(app, debug=True, port=5000)
