#!/bin/zsh
set -eu
cd "${0:A:h}"
dest=Paperdesk.app/Contents
mkdir -p "$dest"/{Resources/ui,MacOS} .build/Paperdesk.iconset
export CLANG_MODULE_CACHE_PATH="$PWD/.build/module-cache"
if [[ ! -f .build/Paperdesk.icns || icon.swift -nt .build/Paperdesk.icns ]]; then
    swift icon.swift
    /usr/bin/python3 icns.py
fi
if [[ ! -f .build/Paperdesk || src/main.swift -nt .build/Paperdesk ]]; then
    swiftc -O -o .build/Paperdesk src/main.swift -framework AppKit -framework WebKit
fi
cp .build/Paperdesk "$dest/MacOS/"
cp Info.plist "$dest/"
cp src/*.py resources/*.gz resources/*.whl resources/fo.zip .build/Paperdesk.icns "$dest/Resources/"
cp src/ui/* "$dest/Resources/ui/"
/usr/bin/unzip -qo resources/logos.zip -d "$dest/Resources/ui"
codesign --force --sign - Paperdesk.app
codesign --verify --strict Paperdesk.app
