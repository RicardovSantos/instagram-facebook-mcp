"""Fila de publicações agendadas, contagem diária de posts e controle de hashtags (SQLite)."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from typing import Any


class Fila:
    def __init__(self, caminho: str):
        self.caminho = caminho
        try:
            os.makedirs(os.path.dirname(caminho) or ".", exist_ok=True)
        except OSError:
            pass
        self._lock = threading.Lock()
        with self._con() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS agendados (
                id TEXT PRIMARY KEY, payload TEXT NOT NULL, quando_utc REAL NOT NULL, status TEXT NOT NULL,
                criado REAL NOT NULL, atualizado REAL NOT NULL, tentativas INTEGER NOT NULL DEFAULT 0,
                proxima REAL, creation_id TEXT, resultado TEXT, erro TEXT)""")
            c.execute("CREATE TABLE IF NOT EXISTS publicadas (id INTEGER PRIMARY KEY AUTOINCREMENT, quando REAL, "
                      "media_id TEXT, origem TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS hashtags (tag TEXT, quando REAL)")

    def _con(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.caminho, timeout=15)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        return c

    # ---------------------------------------------------------------- agendados

    def agendar(self, payload: dict, quando_utc: float) -> str:
        agora = time.time()
        with self._lock, self._con() as c:
            for _ in range(10):
                novo = "AG-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
                if not c.execute("SELECT 1 FROM agendados WHERE id=?", (novo,)).fetchone():
                    break
            c.execute("INSERT INTO agendados (id,payload,quando_utc,status,criado,atualizado,proxima) "
                      "VALUES (?,?,?,?,?,?,?)", (novo, json.dumps(payload, ensure_ascii=False), quando_utc,
                                                 "agendado", agora, agora, quando_utc))
            return novo

    def listar(self, status: str = "", limite: int = 50) -> list[dict]:
        with self._con() as c:
            if status:
                linhas = c.execute("SELECT * FROM agendados WHERE status=? ORDER BY quando_utc LIMIT ?",
                                   (status, limite)).fetchall()
            else:
                linhas = c.execute("SELECT * FROM agendados ORDER BY quando_utc DESC LIMIT ?", (limite,)).fetchall()
        return [self._item(l) for l in linhas]

    def ver(self, id_: str) -> dict | None:
        with self._con() as c:
            l = c.execute("SELECT * FROM agendados WHERE id=?", ((id_ or "").strip().upper(),)).fetchone()
        return self._item(l) if l else None

    @staticmethod
    def _item(l: sqlite3.Row) -> dict:
        d = dict(l)
        d["payload"] = json.loads(d["payload"])
        return d

    def cancelar(self, id_: str) -> bool:
        with self._lock, self._con() as c:
            r = c.execute("UPDATE agendados SET status='cancelado', atualizado=? WHERE id=? AND status='agendado'",
                          (time.time(), (id_ or "").strip().upper()))
            return r.rowcount > 0

    def recuperar_travados(self, apos_s: int = 900) -> int:
        """Item preso em 'publicando' (servidor caiu no meio) volta para a fila; o creation_id evita duplicar."""
        agora = time.time()
        with self._lock, self._con() as c:
            r = c.execute("UPDATE agendados SET status='agendado', atualizado=? WHERE status='publicando' "
                          "AND atualizado < ?", (agora, agora - apos_s))
            return r.rowcount

    def pegar_vencido(self, agora: float | None = None) -> dict | None:
        agora = agora or time.time()
        with self._lock, self._con() as c:
            l = c.execute("SELECT * FROM agendados WHERE status='agendado' AND proxima <= ? "
                          "ORDER BY proxima LIMIT 1", (agora,)).fetchone()
            if not l:
                return None
            c.execute("UPDATE agendados SET status='publicando', atualizado=? WHERE id=?", (agora, l["id"]))
            return self._item(l)

    def salvar_creation(self, id_: str, creation_id: str) -> None:
        with self._lock, self._con() as c:
            c.execute("UPDATE agendados SET creation_id=?, atualizado=? WHERE id=?", (creation_id, time.time(), id_))

    def concluir(self, id_: str, resultado: dict) -> None:
        with self._lock, self._con() as c:
            c.execute("UPDATE agendados SET status='publicado', resultado=?, erro=NULL, atualizado=? WHERE id=?",
                      (json.dumps(resultado, ensure_ascii=False), time.time(), id_))

    def marcar(self, id_: str, status: str, erro: str = "") -> None:
        with self._lock, self._con() as c:
            c.execute("UPDATE agendados SET status=?, erro=?, atualizado=? WHERE id=?",
                      (status, erro[:500], time.time(), id_))

    def adiar(self, id_: str, ate: float, motivo: str) -> None:
        with self._lock, self._con() as c:
            c.execute("UPDATE agendados SET status='agendado', proxima=?, erro=?, atualizado=? WHERE id=?",
                      (ate, motivo[:500], time.time(), id_))

    def falhar(self, id_: str, erro: str, max_tentativas: int = 3, espera_s: int = 300) -> str:
        """Conta a tentativa; devolve o novo status ('agendado' para tentar de novo, ou 'falhou')."""
        agora = time.time()
        with self._lock, self._con() as c:
            t = c.execute("SELECT tentativas FROM agendados WHERE id=?", (id_,)).fetchone()
            tentativas = (t["tentativas"] if t else 0) + 1
            if tentativas >= max_tentativas:
                c.execute("UPDATE agendados SET status='falhou', tentativas=?, erro=?, atualizado=? WHERE id=?",
                          (tentativas, erro[:500], agora, id_))
                return "falhou"
            c.execute("UPDATE agendados SET status='agendado', tentativas=?, erro=?, proxima=?, atualizado=? WHERE id=?",
                      (tentativas, erro[:500], agora + espera_s, agora, id_))
            return "agendado"

    # ---------------------------------------------------------------- contagens

    def registrar_publicada(self, media_id: str, origem: str) -> None:
        with self._lock, self._con() as c:
            c.execute("INSERT INTO publicadas (quando, media_id, origem) VALUES (?,?,?)",
                      (time.time(), media_id, origem))

    def contar_publicadas(self, desde: float) -> int:
        with self._con() as c:
            return c.execute("SELECT COUNT(*) FROM publicadas WHERE quando >= ?", (desde,)).fetchone()[0]

    def registrar_hashtag(self, tag: str) -> None:
        with self._lock, self._con() as c:
            c.execute("INSERT INTO hashtags (tag, quando) VALUES (?,?)", (tag.lower(), time.time()))

    def hashtags_recentes(self, desde: float) -> set[str]:
        with self._con() as c:
            return {r["tag"] for r in c.execute("SELECT DISTINCT tag FROM hashtags WHERE quando >= ?", (desde,))}
