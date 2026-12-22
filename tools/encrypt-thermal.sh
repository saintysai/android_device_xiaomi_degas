#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../configs/thermal"
key=$(printf 'thermalopenssl.h' | od -An -tx1 | tr -d ' \n')
for src in *.txt; do
    openssl enc -aes-128-cbc -K "$key" -iv "$key" -in "$src" -out "${src%.txt}.conf"
done
