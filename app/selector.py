"""Sélection intelligente des passages : Claude (si configuré) ou heuristique locale."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict

from . import config

# --------------------------------------------------------------------------- modèle de données


@dataclass
class Clip:
    start: float
    end: float
    title: str = ""
    hook_text: str = ""
    score: int = 50
    breakdown: dict = field(default_factory=dict)
    justification: str = ""
    keywords: list[str] = field(default_factory=list)
    emojis: dict[str, str] = field(default_factory=dict)
    description: str = ""
    hashtags: list[str] = field(default_factory=list)
    teaser: dict | None = None  # {"start": s, "end": e} : extrait accrocheur placé en tête
    source: str = "ai"

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- prompt Claude

SYSTEM_PROMPT = """Tu es un monteur vidéo senior spécialisé dans les formats courts viraux \
(TikTok, Instagram Reels, YouTube Shorts). On te donne la transcription horodatée d'une vidéo longue. \
Ta mission : repérer les passages qui fonctionneront seuls, en vertical, auprès d'une audience qui \
scrolle et décide en moins de 2 secondes de rester ou non.

Un bon clip :
- commence sur une phrase qui capte immédiatement (question, affirmation forte, chiffre, tension, contre-intuition) \
— jamais sur « euh », « donc », « et puis » ni au milieu d'une idée ;
- forme une idée complète, compréhensible sans le reste de la vidéo, avec une chute ou une conclusion nette ;
- a un bon rythme (peu de blancs, pas de digression) et apporte une valeur claire : émotion, info, humour, histoire.

Pour chaque clip, si la meilleure phrase d'accroche se trouve plus loin dans le passage, propose-la en « teaser » \
(2 à 5 s, extraite à l'intérieur du clip) : elle sera jouée en tête avant le début du clip. \
Sinon mets use=false.

Note chaque clip sur 100 (score global) et détaille : hook, flow, value, trend (chacun sur 25), \
puis justifie le score en une ou deux phrases concrètes qui citent ce qui rend le passage fort ou faible.
Donne aussi : un titre court, un texte d'accroche à afficher à l'écran pendant les premières secondes \
(max 8 mots), 3 à 8 mots-clés à mettre en évidence dans les sous-titres (mots exacts présents dans le passage), \
des emojis associés à certains de ces mots, une description courte pour la publication (deux phrases maximum) et des hashtags.
Les horodatages doivent correspondre exactement à la transcription. Ne chevauche pas les clips. \
Rédige dans la langue de la vidéo."""

CLIP_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "title": {"type": "string"},
                    "hook_text": {"type": "string"},
                    "teaser": {
                        "type": "object",
                        "properties": {
                            "use": {"type": "boolean"},
                            "start": {"type": "number"},
                            "end": {"type": "number"},
                        },
                        "required": ["use", "start", "end"],
                        "additionalProperties": False,
                    },
                    "score": {"type": "integer"},
                    "breakdown": {
                        "type": "object",
                        "properties": {
                            "hook": {"type": "integer"},
                            "flow": {"type": "integer"},
                            "value": {"type": "integer"},
                            "trend": {"type": "integer"},
                        },
                        "required": ["hook", "flow", "value", "trend"],
                        "additionalProperties": False,
                    },
                    "justification": {"type": "string"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "emojis": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"word": {"type": "string"}, "emoji": {"type": "string"}},
                            "required": ["word", "emoji"],
                            "additionalProperties": False,
                        },
                    },
                    "description": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "start", "end", "title", "hook_text", "teaser", "score", "breakdown",
                    "justification", "keywords", "emojis", "description", "hashtags",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["clips"],
    "additionalProperties": False,
}


def claude_client():
    """Retourne un client Anthropic, ou None si aucun identifiant n'est disponible."""
    try:
        import anthropic

        return anthropic.Anthropic()
    except Exception:
        return None


def _call_claude_json(system: str, user: str, schema: dict, effort: str = "high") -> dict:
    client = claude_client()
    if client is None:
        raise RuntimeError("Aucun identifiant Anthropic (lancez `ant auth login` ou définissez ANTHROPIC_API_KEY).")
    with client.beta.messages.stream(
        model=config.CLAUDE_MODEL,
        max_tokens=32000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        system=system,
        messages=[{"role": "user", "content": user}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude a refusé la requête.")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("Réponse de Claude tronquée (max_tokens).")
    text = "".join(b.text for b in msg.content if b.type == "text")
    return json.loads(text)


def _format_transcript(transcript: dict) -> str:
    return "\n".join(f"[{s['s']:.2f} - {s['e']:.2f}] {s['text']}" for s in transcript["segments"])


def select_with_claude(
    transcript: dict, n_clips: int, min_dur: float, max_dur: float, instructions: str = "", min_score: int = 0,
    auto: bool = False,
) -> list[Clip]:
    user = f"Durée totale : {transcript['duration']:.1f} s. Langue détectée : {transcript['language']}.\n"
    if auto:
        user += (
            f"Nombre de clips automatique : propose TOUS les passages qui feraient un bon short (au plus {n_clips}), "
            f"chacun entre {min_dur:.0f} et {max_dur:.0f} secondes, classés du meilleur au moins bon. "
            "Aucun passage moyen pour faire du nombre : seulement ceux qui accrochent vraiment.\n"
        )
    else:
        user += (
            f"Propose au maximum {n_clips} clips, chacun entre {min_dur:.0f} et {max_dur:.0f} secondes, "
            "classés du meilleur au moins bon. C'est un plafond, pas un objectif : ne complète pas avec des passages "
            "faibles, mieux vaut moins de clips mais de bons clips.\n"
        )
    if min_score:
        user += f"Ne propose que des clips dont le score atteint au moins {min_score}/100.\n"
    if instructions.strip():
        user += f"Consigne de l'utilisateur (prioritaire) : {instructions.strip()}\n"
    user += "\n<transcription>\n" + _format_transcript(transcript) + "\n</transcription>"

    data = _call_claude_json(SYSTEM_PROMPT, user, CLIP_SCHEMA)
    clips = []
    for c in data.get("clips", []):
        teaser = c.get("teaser") or {}
        clips.append(
            Clip(
                start=float(c["start"]),
                end=float(c["end"]),
                title=c.get("title", ""),
                hook_text=c.get("hook_text", ""),
                score=int(c.get("score", 50)),
                breakdown=c.get("breakdown", {}),
                justification=c.get("justification", ""),
                keywords=c.get("keywords", []),
                emojis={e["word"].lower(): e["emoji"] for e in c.get("emojis", []) if e.get("word")},
                description=c.get("description", ""),
                hashtags=c.get("hashtags", []),
                teaser={"start": float(teaser["start"]), "end": float(teaser["end"])} if teaser.get("use") else None,
                source="ai",
            )
        )
    return clips


# --------------------------------------------------------------------------- heuristique locale

HOOK_WORDS = {
    "fr": "pourquoi comment secret erreur jamais personne incroyable vrai vérité problème attention "
    "meilleur pire choc important arrêtez découvert raison imaginez honnêtement argent".split(),
    "en": "why how secret mistake never nobody incredible truth problem stop best worst shocking "
    "important discovered reason imagine honestly money".split(),
}


def _sentences(transcript: dict) -> list[dict]:
    """Découpe en phrases à partir des mots (ponctuation forte ou pause > 0,7 s)."""
    sentences, cur = [], []
    words = [w for seg in transcript["segments"] for w in seg["words"]]
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if re.search(r"[.!?…]$", w["w"]) or nxt is None or nxt["s"] - w["e"] > 0.7:
            sentences.append({"s": cur[0]["s"], "e": cur[-1]["e"], "text": " ".join(x["w"] for x in cur), "words": cur})
            cur = []
    return sentences


def select_heuristic(transcript: dict, n_clips: int, min_dur: float, max_dur: float) -> list[Clip]:
    lang = "fr" if transcript.get("language", "fr") == "fr" else "en"
    hooks = set(HOOK_WORDS[lang])
    sents = _sentences(transcript)
    candidates = []
    for i, first in enumerate(sents):
        text0 = first["text"].lower()
        if re.match(r"^(euh|donc|et|mais|alors|um|uh|so|and|but)\b", text0):
            continue
        end_idx = i
        while end_idx + 1 < len(sents) and sents[end_idx + 1]["e"] - first["s"] <= max_dur:
            end_idx += 1
            if sents[end_idx]["e"] - first["s"] >= (min_dur + max_dur) / 2:
                break
        dur = sents[end_idx]["e"] - first["s"]
        if dur < min_dur:
            continue
        group = sents[i : end_idx + 1]
        words = [w for s in group for w in s["words"]]
        speech = sum(w["e"] - w["s"] for w in words)
        density = speech / dur
        hook_score = 0.0
        if "?" in first["text"] or "!" in first["text"]:
            hook_score += 8
        if re.search(r"\d", first["text"]):
            hook_score += 5
        hook_score += 4 * sum(1 for w in first["words"] if re.sub(r"\W", "", w["w"].lower()) in hooks)
        body_hooks = sum(1 for w in words if re.sub(r"\W", "", w["w"].lower()) in hooks)
        ending = 6 if re.search(r"[.!?]$", group[-1]["text"]) else 0
        score = min(100, int(35 * density + min(hook_score, 25) + min(body_hooks * 2, 15) + ending + 10))
        candidates.append((score, first["s"], sents[end_idx]["e"], group, hook_score, density))

    candidates.sort(key=lambda c: -c[0])
    chosen: list[Clip] = []
    for score, s, e, group, hook_score, density in candidates:
        if any(not (e <= c.start or s >= c.end) for c in chosen):
            continue
        kw = sorted(
            {re.sub(r"[^\w'-]", "", w["w"]) for st in group for w in st["words"] if len(re.sub(r"\W", "", w["w"])) >= 7},
            key=len, reverse=True,
        )[:5]
        first_text = group[0]["text"]
        chosen.append(
            Clip(
                start=s, end=e,
                title=first_text[:60],
                hook_text=" ".join(first_text.split()[:7]),
                score=score,
                breakdown={"hook": min(25, int(hook_score)), "flow": min(25, int(density * 25)), "value": 12, "trend": 10},
                justification=(
                    f"Sélection heuristique (sans IA) : débit de parole {density:.0%}, "
                    f"accroche {'forte' if hook_score >= 8 else 'moyenne'}, idée terminée par une phrase complète."
                ),
                keywords=kw,
                description=first_text,
                source="heuristic",
            )
        )
        if len(chosen) >= n_clips:
            break
    return chosen


# --------------------------------------------------------------------------- post-traitement


def snap_to_words(clips: list[Clip], words: list[dict], min_dur: float, max_dur: float, total: float) -> list[Clip]:
    """Aligne débuts/fins sur des frontières de mots, borne les durées et retire les chevauchements."""
    if not words:
        return clips
    out: list[Clip] = []
    for c in sorted(clips, key=lambda c: -c.score):
        inside = [w for w in words if w["e"] > c.start - 0.25 and w["s"] < c.end + 0.25]
        if not inside:
            continue
        s = max(0.0, inside[0]["s"] - 0.12)
        e = min(total, inside[-1]["e"] + 0.35)
        if e - s > max_dur * 1.15:
            e = s + max_dur
            last = [w for w in inside if w["e"] <= e]
            if last:
                e = last[-1]["e"] + 0.3
        if e - s < min(min_dur, 5):
            continue
        if any(not (e <= o.start or s >= o.end) for o in out):
            continue
        c.start, c.end = round(s, 3), round(e, 3)
        if c.teaser:
            ts, te = c.teaser["start"], c.teaser["end"]
            tw = [w for w in words if w["s"] >= ts - 0.2 and w["e"] <= te + 0.2]
            if tw and 1.0 <= tw[-1]["e"] - tw[0]["s"] <= 7 and tw[0]["s"] > c.start + 1.0:
                c.teaser = {"start": round(tw[0]["s"] - 0.05, 3), "end": round(tw[-1]["e"] + 0.15, 3)}
            else:
                c.teaser = None
        out.append(c)
    return out


def select_clips(
    transcript: dict, n_clips: int, min_dur: float, max_dur: float, use_ai: bool = True, instructions: str = "",
    min_score: int = 0,
) -> tuple[list[Clip], str]:
    """Retourne (clips, message). Bascule sur l'heuristique si Claude est indisponible.
    n_clips <= 0 : nombre automatique, selon la durée de la vidéo et la qualité des passages."""
    auto = n_clips <= 0
    if auto:
        # plafond : environ un clip par 2 minutes de vidéo (3 à 30) ; seuls les bons passages sont gardés
        n_clips = int(min(30, max(3, round(transcript["duration"] / 120))))
    words = [w for seg in transcript["segments"] for w in seg["words"]]
    note = ""
    clips: list[Clip] = []
    if use_ai:
        try:
            clips = select_with_claude(transcript, n_clips, min_dur, max_dur, instructions, min_score, auto)
            note = f"Sélection par IA ({config.CLAUDE_MODEL})."
        except Exception as exc:  # noqa: BLE001
            reason = str(exc)
            if "authentication" in reason.lower() or "api_key" in reason:
                reason = "aucun identifiant Anthropic configuré"
            note = f"IA indisponible ({reason[:200]}) — sélection heuristique utilisée."
    if not clips:
        clips = select_heuristic(transcript, n_clips, min_dur, max_dur)
        note = note or "Sélection heuristique."
    clips = snap_to_words(clips, words, min_dur, max_dur, transcript["duration"])
    clips.sort(key=lambda c: -c.score)
    if auto and clips:
        # mode auto : on écarte les passages nettement moins bons que le meilleur
        min_score = max(min_score, int(clips[0].score * 0.85))
    if min_score:
        kept = [c for c in clips if c.score >= min_score]
        if len(kept) < len(clips):
            note += f" {len(clips) - len(kept)} passage(s) sous le score minimum ({min_score}) écarté(s)."
        clips = kept or clips[:1]  # jamais zéro : on garde au moins le meilleur
    clips = clips[:n_clips]
    if auto:
        note += f" Nombre de clips automatique : {len(clips)} retenu(s)."
    return clips, note


# --------------------------------------------------------------------------- traduction des sous-titres

TRANSLATE_SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {"type": "string"}}},
    "required": ["lines"],
    "additionalProperties": False,
}


def translate_lines(lines: list[str], target_lang: str) -> list[str]:
    """Traduit une liste de lignes de sous-titres en conservant le nombre de lignes."""
    if not lines:
        return lines
    numbered = "\n".join(f"{i}\t{t}" for i, t in enumerate(lines))
    data = _call_claude_json(
        "Tu traduis des sous-titres de vidéos courtes. Traduction naturelle et concise, même registre, "
        "une ligne traduite par ligne source, dans le même ordre.",
        f"Langue cible : {target_lang}. Retourne exactement {len(lines)} lignes.\n\n{numbered}",
        TRANSLATE_SCHEMA,
        effort="low",
    )
    out = data.get("lines", [])
    if len(out) != len(lines):
        raise RuntimeError("La traduction n'a pas renvoyé le bon nombre de lignes.")
    return out
