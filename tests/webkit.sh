#!/bin/zsh
set -eu
cd "${0:A:h}/.."
export CLANG_MODULE_CACHE_PATH="$PWD/.build/module-cache"
swiftc -o .build/test-webkit tests/WebKit.swift -framework AppKit -framework WebKit
/usr/bin/python3 -B - <<'PY' | .build/test-webkit
import sys,tempfile,json
from pathlib import Path
sys.path.insert(0,"Paperdesk.app/Contents/Resources")
from worker import Worker
from markets import angel_time
from unittest.mock import patch
with tempfile.TemporaryDirectory() as tmp, patch('time.time',return_value=angel_time('21-Dec-2026 10:05:00')):
    w=Worker(Path(sys.path[0]),Path(tmp))
    s=w.state('terminal')
    s['config']['rf']=5
    s['items']['test']=dict(sym="NIFTY",form="Option",ex="NFO",strike=100,cp="CE",expiry="2027-12-21",ccy="INR")
    s['models']['test']=dict(days=365,iv=20,underlying=100,mark=12)
    s['account']['rows']=[dict(key="test",sym="NIFTY",mult=10,qty=1,pnl=0,avg=10)]
    terms=dict(op='manual',action='add',kind='FD',cost=100000,name="Deposit",start='2025-01-01',maturity='2026-01-01',frequency="Quarterly",rate=8)
    preview=w.handle(dict(terms,preview=True))
    w.handle(terms)
    chain=w.handle(dict(op='state',tab='chain',selection=dict(exchange='NFO',root='NIFTY')))
    print(json.dumps(dict(terminal=s,preview=preview,portfolio=w.state('portfolio'),chain=chain,
                          activity=w.state('activity'),analytics=w.state('analytics'))))
PY
