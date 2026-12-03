#!/usr/bin/env bash
# Commit y push a main de un clon, con reintentos. Lo usan los pasos de empuje de diario.yml.
#
#   bash .github/scripts/empujar.sh <clon> <mensaje> <ruta> [<ruta>...]
#
# Agrega cada ruta que exista (una que falte no impide agregar las demás). Si no hay nada nuevo,
# no hace nada. La clave SSH la elige GIT_SSH_COMMAND, que pone quien lo llama.
# Nunca imprime contenido: solo si hubo algo para guardar.
set -euo pipefail

clon="$1"
mensaje="$2"
shift 2

cd "$clon"
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for ruta in "$@"; do
  if [ -e "$ruta" ]; then
    git add -- "$ruta"
  fi
done
if git diff --cached --quiet; then
  echo "${clon}: nada nuevo para guardar."
  exit 0
fi
git commit --quiet -m "$mensaje"
for intento in 1 2 3; do
  if git push --quiet origin HEAD:main; then
    echo "${clon}: guardado."
    exit 0
  fi
  sleep $((intento * 10))
  git pull --quiet --rebase origin main
done
echo "::error::No se pudo empujar ${clon}."
exit 1
