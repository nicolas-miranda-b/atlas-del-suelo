# Clave de despliegue para un solo paso. Se carga con `source`, no se ejecuta:
#
#   env:
#     CLAVE_DESPLIEGUE: ${{ secrets.CRUDO_DEPLOY_KEY }}
#   run: |
#     source .github/scripts/clave.sh
#     git clone ... (o empujar.sh)
#
# Deja la clave en una carpeta temporal que se borra cuando termina el shell del paso, también si el paso
# falla. Pone GIT_SSH_COMMAND solo para ese shell y saca la clave del entorno, así git y sus hijos no la
# ven como variable. Los pasos que corren código del proyecto o de sus dependencias no la cargan.

if [ -z "${CLAVE_DESPLIEGUE:-}" ]; then
  echo "::error::Falta CLAVE_DESPLIEGUE en el env del paso."
  exit 1
fi
_carpeta_clave="$(umask 077 && mktemp -d "${RUNNER_TEMP:-/tmp}/clave.XXXXXXXX")"
trap 'rm -rf -- "$_carpeta_clave"' EXIT
trap 'exit 143' INT TERM
(umask 077 && printf '%s\n' "$CLAVE_DESPLIEGUE" > "$_carpeta_clave/id")
unset CLAVE_DESPLIEGUE
# Clave de host publicada por GitHub (no se confía en ssh-keyscan).
echo "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" > "$_carpeta_clave/known_hosts"
export GIT_SSH_COMMAND="ssh -i '$_carpeta_clave/id' -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile='$_carpeta_clave/known_hosts'"
