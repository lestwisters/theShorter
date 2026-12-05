"""Emojis en rapport avec le texte, sans IA : dictionnaire de racines de mots (français + anglais).

Une racine de 4 lettres ou plus couvre aussi les mots qui commencent par elle (« gagn » → gagner, gagné, gagnant).
Les racines plus courtes ne valent que pour le mot exact. Les accents sont ignorés.
"""
from __future__ import annotations

import re
import unicodedata

_RAW: dict[str, str] = {
    # argent / business
    "argent": "💰", "money": "💰", "fric": "💰", "thune": "💰", "euro": "💶", "dollar": "💵", "cash": "💵",
    "riche": "🤑", "rich": "🤑", "million": "💸", "milliard": "💸", "billion": "💸", "payer": "💳", "paye": "💳",
    "achet": "🛒", "acheter": "🛒", "vend": "🏷️", "prix": "🏷️", "price": "🏷️", "gratuit": "🆓", "free": "🆓",
    "business": "💼", "entreprise": "🏢", "boite": "🏢", "travail": "💼", "boulot": "💼", "work": "💼",
    "client": "🤝", "deal": "🤝", "invest": "📈", "croissance": "📈", "growth": "📈", "chiffre": "📊",
    "statisti": "📊", "data": "📊", "donnee": "📊", "banque": "🏦", "bank": "🏦", "crypto": "🪙", "bitcoin": "🪙",
    # réussite / échec
    "gagn": "🏆", "win": "🏆", "victoire": "🏆", "champion": "🏆", "succes": "🏆", "success": "🏆", "reussi": "✅",
    "premier": "🥇", "first": "🥇", "record": "🥇", "meilleur": "👑", "best": "👑", "roi": "👑", "king": "👑",
    "perd": "😵", "lose": "😵", "loser": "😵", "echec": "❌", "rate": "❌", "fail": "❌", "erreur": "⚠️",
    "error": "⚠️", "bug": "🐛", "probleme": "⚠️", "problem": "⚠️", "attention": "⚠️", "danger": "☠️",
    "objectif": "🎯", "goal": "🎯", "cible": "🎯", "target": "🎯", "but": "🎯", "precis": "🎯",
    "niveau": "📶", "level": "🆙", "upgrade": "⬆️", "monte": "⬆️", "baisse": "⬇️",
    # émotions
    "rire": "😂", "drole": "😂", "funny": "😂", "lol": "😂", "mdr": "😂", "blague": "🤣", "joke": "🤣",
    "content": "😊", "heureux": "😊", "happy": "😊", "joie": "😄", "triste": "😢", "sad": "😢", "pleur": "😭",
    "cry": "😭", "peur": "😱", "scared": "😱", "fear": "😱", "flipp": "😱", "terrifi": "😱", "choc": "😱",
    "shock": "😱", "incroyable": "🤯", "insane": "🤯", "fou": "🤯", "folle": "🤯", "crazy": "🤯", "dingue": "🤯",
    "ouf": "🤯", "mind": "🤯", "wow": "😮", "surpris": "😮", "colere": "😡", "enerv": "😡", "angry": "😡",
    "rage": "😡", "amour": "❤️", "aime": "❤️", "love": "❤️", "adore": "😍", "coeur": "❤️", "heart": "❤️",
    "beau": "😍", "belle": "😍", "beautiful": "😍", "magnifique": "😍", "cool": "😎", "stylé": "😎", "style": "😎",
    "genial": "🤩", "awesome": "🤩", "parfait": "👌", "perfect": "👌", "bizarre": "🤨", "weird": "🤨",
    "chelou": "🤨", "doute": "🤔", "pense": "🤔", "think": "🤔", "pourquoi": "🤔", "why": "🤔", "question": "❓",
    "comment": "🤔", "secret": "🤫", "cache": "🤫", "hidden": "🤫", "mensonge": "🤥", "lie": "🤥",
    "honte": "😳","fatigu": "😴", "tired": "😴", "dormir": "😴", "sleep": "😴", "ennui": "🥱",
    "boring": "🥱", "stress": "😰", "calme": "😌", "merci": "🙏", "thanks": "🙏", "please": "🙏", "svp": "🙏",
    "bravo": "👏", "felicit": "👏", "applaud": "👏", "ok": "👌", "oui": "👍", "yes": "👍", "non": "👎", "nope": "👎",
    # intensité / énergie
    "feu": "🔥", "fire": "🔥", "chaud": "🔥", "hot": "🔥", "brul": "🔥", "explos": "💥", "boom": "💥",
    "puissan": "💪", "power": "💪", "fort": "💪", "strong": "💪", "force": "💪", "muscle": "💪", "sport": "🏋️",
    "energie": "⚡", "energy": "⚡", "rapide": "⚡", "vite": "⚡", "fast": "⚡", "speed": "⚡", "eclair": "⚡",
    "lent": "🐢", "slow": "🐢", "attend": "⏳", "wait": "⏳", "temps": "⏱️", "time": "⏱️", "minute": "⏱️",
    "seconde": "⏱️", "heure": "🕐", "hour": "🕐", "jour": "📅", "day": "📅", "semaine": "📅", "mois": "📅",
    "annee": "📅", "year": "📅", "demain": "📅", "nuit": "🌙", "night": "🌙", "soleil": "☀️", "sun": "☀️",
    "pluie": "🌧️", "rain": "🌧️", "neige": "❄️", "snow": "❄️", "froid": "🥶", "cold": "🥶",
    "nouveau": "🆕", "new": "🆕", "nouvelle": "🆕", "top": "🔝", "fin": "🏁", "end": "🏁", "start": "🚀",
    "commenc": "🚀", "lanc": "🚀", "launch": "🚀", "fusee": "🚀", "rocket": "🚀", "decoll": "🚀",
    "stop": "🛑", "arret": "🛑", "interdit": "🚫", "jamais": "🚫", "never": "🚫", "toujours": "♾️", "always": "♾️",
    "infini": "♾️", "magie": "✨", "magic": "✨", "astuce": "💡", "tip": "💡", "idee": "💡", "idea": "💡",
    "conseil": "💡", "hack": "💡", "solution": "💡", "comprend": "🧠", "cerveau": "🧠", "brain": "🧠",
    "intelligen": "🧠", "smart": "🧠", "apprend": "📚", "learn": "📚", "etudi": "📚", "ecole": "🏫", "school": "🏫",
    "livre": "📖", "book": "📖", "lire": "📖", "ecrire": "✍️", "write": "✍️", "note": "📝", "liste": "📝",
    "important": "❗", "urgent": "🚨", "alerte": "🚨", "alert": "🚨", "verite": "💯", "vrai": "💯", "true": "💯",
    "faux": "❌", "false": "❌","totalement": "💯", "exactement": "💯", "exactly": "💯",
    # tech / création
    "ordinateur": "💻", "ordi": "💻", "pc": "💻", "computer": "💻", "laptop": "💻", "code": "👨‍💻",
    "coder": "👨‍💻", "codeur": "👨‍💻", "program": "👨‍💻", "develop": "👨‍💻", "dev": "👨‍💻", "logiciel": "💾",
    "software": "💾", "appli": "📱", "app": "📱", "telephone": "📱", "phone": "📱", "portable": "📱",
    "internet": "🌐", "web": "🌐", "site": "🌐", "google": "🔎", "cherch": "🔎", "search": "🔎", "trouv": "🔎",
    "robot": "🤖", "ia": "🤖", "ai": "🤖", "intelligence": "🤖", "chatgpt": "🤖", "claude": "🤖", "algorithm": "🤖",
    "jeu": "🎮", "jeux": "🎮", "game": "🎮", "gaming": "🎮", "gamer": "🎮", "joueur": "🎮", "player": "🎮",
    "manette": "🎮", "console": "🎮", "video": "🎬", "film": "🎬", "movie": "🎬", "camera": "🎥", "filme": "🎥",
    "photo": "📸", "image": "🖼️", "dessin": "🎨", "draw": "🎨", "art": "🎨", "design": "🎨", "couleur": "🎨",
    "color": "🎨", "creer": "🛠️", "create": "🛠️", "construi": "🏗️", "build": "🏗️", "outil": "🛠️", "tool": "🛠️",
    "repar": "🔧", "fix": "🔧", "modele": "🧩", "model": "🧩", "blender": "🧊", "3d": "🧊", "animation": "🎞️",
    "youtube": "▶️", "youtubeur": "▶️", "abonn": "🔔", "subscri": "🔔", "like": "👍", "partag": "🔁",
    "share": "🔁", "commentaire": "💬", "parle": "🗣️", "dire": "🗣️", "dit": "🗣️", "talk": "🗣️", "say": "🗣️",
    "ecoute": "👂", "listen": "👂", "regard": "👀", "voir": "👀", "look": "👀", "see": "👀", "watch": "👀",
    "musique": "🎵", "music": "🎵", "chanson": "🎤", "song": "🎤", "chant": "🎤", "son": "🔊", "sound": "🔊",
    "bruit": "🔊", "silence": "🤫",
    # guerre / jeu de stratégie
    "attaque": "⚔️", "attack": "⚔️", "combat": "⚔️", "fight": "⚔️", "bataille": "⚔️", "battle": "⚔️",
    "guerre": "⚔️", "war": "⚔️", "epee": "🗡️", "sword": "🗡️", "defens": "🛡️", "defend": "🛡️", "bouclier": "🛡️",
    "shield": "🛡️", "protect": "🛡️", "tour": "🗼", "tower": "🗼", "chateau": "🏰", "castle": "🏰", "base": "🏰",
    "village": "🏘️", "canon": "💣", "bombe": "💣", "bomb": "💣", "tir": "🎯", "shoot": "🎯", "arme": "🔫",
    "mort": "💀", "dead": "💀", "die": "💀", "tue": "💀", "kill": "💀", "detrui": "💥", "destroy": "💥",
    "ennemi": "👿", "enemy": "👿", "monstre": "👹", "monster": "👹", "boss": "👹", "dragon": "🐉", "geant": "🦍",
    "giant": "🦍", "sorcier": "🧙", "wizard": "🧙", "magicien": "🧙", "archer": "🏹", "fleche": "🏹",
    "soldat": "💂", "armee": "🪖", "army": "🪖", "strategie": "♟️", "strategy": "♟️", "plan": "🗺️", "carte": "🗺️",
    "map": "🗺️", "tresor": "💎", "treasure": "💎", "diamant": "💎", "gemme": "💎", "gem": "💎", "or": "🪙",
    "gold": "🪙", "piece": "🪙", "coin": "🪙", "elixir": "🧪", "potion": "🧪", "clan": "🛡️", "equipe": "👥",
    "team": "👥", "ami": "🫂", "friend": "🫂", "pote": "🫂", "groupe": "👥", "famille": "👨‍👩‍👧", "family": "👨‍👩‍👧",
    # vie quotidienne
    "manger": "🍔", "mange": "🍔", "eat": "🍔", "food": "🍔", "bouffe": "🍔", "pizza": "🍕", "burger": "🍔",
    "cafe": "☕", "coffee": "☕", "boire": "🥤", "drink": "🥤", "eau": "💧", "water": "💧", "biere": "🍺",
    "beer": "🍺", "vin": "🍷", "wine": "🍷", "fete": "🎉", "party": "🎉", "anniversaire": "🎂", "birthday": "🎂",
    "cadeau": "🎁", "gift": "🎁", "voiture": "🚗", "car": "🚗", "auto": "🚗", "avion": "✈️", "plane": "✈️",
    "voyage": "✈️", "travel": "✈️", "train": "🚆", "velo": "🚲", "bike": "🚲", "maison": "🏠", "home": "🏠",
    "house": "🏠", "ville": "🏙️", "city": "🏙️", "monde": "🌍", "world": "🌍", "planete": "🌍", "terre": "🌍",
    "france": "🇫🇷", "francais": "🇫🇷", "paris": "🗼", "chien": "🐶", "dog": "🐶", "chat": "🐱", "cat": "🐱",
    "animal": "🐾", "oiseau": "🐦", "bird": "🐦", "poisson": "🐟", "fish": "🐟", "arbre": "🌳", "tree": "🌳",
    "fleur": "🌸", "flower": "🌸", "nature": "🌿", "plage": "🏖️", "beach": "🏖️", "mer": "🌊", "sea": "🌊",
    "montagne": "⛰️", "mountain": "⛰️", "sante": "🩺", "health": "🩺", "malade": "🤒", "sick": "🤒",
    "medecin": "👨‍⚕️", "docteur": "👨‍⚕️", "doctor": "👨‍⚕️", "corps": "🧍", "body": "🧍", "dormi": "😴",
    "bebe": "👶", "baby": "👶", "enfant": "🧒", "kid": "🧒", "homme": "👨", "man": "👨", "femme": "👩",
    "woman": "👩", "fille": "👧", "girl": "👧", "garcon": "👦", "boy": "👦", "gens": "👥", "people": "👥",
    "cle": "🔑", "key": "🔑", "porte": "🚪", "door": "🚪", "lumiere": "💡", "light": "💡", "etoile": "⭐",
    "star": "⭐", "lune": "🌙", "moon": "🌙", "ciel": "🌌", "sky": "🌌", "espace": "🪐", "space": "🪐",
    "science": "🔬", "experience": "🧪", "test": "🧪", "chimie": "🧪", "math": "➗", "calcul": "🧮",
    "loi": "⚖️", "law": "⚖️", "justice": "⚖️", "police": "🚓", "prison": "🔒", "bloqu": "🔒", "lock": "🔒",
    "ouvr": "🔓", "open": "🔓", "cass": "💔", "broke": "💔", "rupture": "💔", "mariage": "💍", "wedding": "💍",
    "vendredi": "📅", "europe": "🇪🇺", "chocolat": "🍫", "magique": "✨", "amis": "🫂", "tuer": "💀",
    "montre": "⌚", "ouvert": "🔓", "lancement": "🚀", "repare": "🔧", "repara": "🔧",
    "cochon": "🐷", "pig": "🐷", "jouer": "🎮", "joue": "🎮", "personnage": "🧍", "character": "🧍",
    "squelette": "💀", "fantome": "👻", "ghost": "👻", "horreur": "😱", "horror": "😱", "zombie": "🧟",
    "ours": "🐻", "bear": "🐻", "lapin": "🐰", "rabbit": "🐰", "poulet": "🐔", "chicken": "🐔",
}

# mots trop courants / ambigus pour déclencher un emoji, même s'ils commencent par une racine
_STOP = {
    "car", "son", "or", "tour", "but", "plan", "piece", "note", "base", "fin", "end", "dit", "dire",
    "top", "say", "voir", "see", "look", "time", "temps", "comment", "pense", "think", "like", "man", "home",
    "chat", "app", "ai", "ia", "test", "rate", "sons", "tours", "pieces", "notes", "bases", "plans", "porte",
    "portes", "content", "contenu", "carte", "cartes", "monte", "baisse", "cache", "light", "open", "vrai",
    "oui", "non", "yes", "ok", "free", "win", "new", "first", "forcement", "coince", "coincer", "coinces",
    "livrer", "livre", "fort", "forte",
}
# mots du filtre ci-dessus qui méritent quand même un emoji quand l'IA les a choisis comme mots-clés
_KEYWORD_OK = {"ia", "ai", "or", "tour", "base", "plan", "carte", "test", "win", "new", "first", "free", "fort"}


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]", "", s)


_LEX = {_plain(k): v for k, v in _RAW.items()}
_STEMS = sorted((k for k in _LEX if len(k) >= 4), key=len, reverse=True)


def lookup(word: str, keyword: bool = False) -> str | None:
    """Emoji associé à un mot (ou None). Les mots-clés autorisent quelques mots courts ambigus."""
    w = _plain(word)
    if len(w) < 2:
        return None
    if w in _STOP and not (keyword and w in _KEYWORD_OK):
        return None
    if w in _LEX:
        return _LEX[w]
    if len(w) >= 4:
        for stem in _STEMS:
            # racine courte : seulement des terminaisons courtes (« pote » → potes, pas « potentiel »)
            if w.startswith(stem) and len(w) - len(stem) <= (3 if len(stem) == 4 else 6):
                return _LEX[stem]
    return None
