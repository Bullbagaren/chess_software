#!/usr/bin/env python3
"""A tiny UCI engine for tests: plays the first legal move and always says +0.31."""

import sys

import chess

board = chess.Board()
for raw in sys.stdin:
    parts = raw.split()
    if not parts:
        continue
    cmd = parts[0]
    if cmd == "uci":
        print("id name FakeFish 1.0")
        print("id author Test Suite")
        print("option name Threads type spin default 1 min 1 max 8")
        print("option name Hash type spin default 16 min 1 max 1024")
        print("option name MultiPV type spin default 1 min 1 max 5")
        print("uciok")
    elif cmd == "isready":
        print("readyok")
    elif cmd == "position":
        if parts[1] == "startpos":
            board = chess.Board()
            rest = parts[2:]
        else:
            board = chess.Board(" ".join(parts[2:8]))
            rest = parts[8:]
        if rest and rest[0] == "moves":
            for uci in rest[1:]:
                board.push_uci(uci)
    elif cmd == "go":
        moves = sorted(board.legal_moves, key=lambda m: m.uci())
        if moves:
            line = [moves[0]]
            reply_board = board.copy()
            reply_board.push(moves[0])
            replies = sorted(reply_board.legal_moves, key=lambda m: m.uci())
            if replies:
                line.append(replies[0])
            print(f"info depth 7 multipv 1 score cp 31 pv {' '.join(m.uci() for m in line)}")
            print(f"bestmove {moves[0].uci()}")
        else:
            print("bestmove 0000")
    elif cmd == "quit":
        break
    sys.stdout.flush()
