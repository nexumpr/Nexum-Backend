# H09-2 - Instalacion reproducible del CloudWatch agent (Amazon Linux 2023, ARM64).
#
# Contrato de este bloque (se inserta en el user-data de I-020):
#   * NO usa repositorios ni Internet: descarga el RPM desde el bucket de artefactos
#     por el gateway endpoint de S3, con el rol de instancia.
#   * Verifica SHA-256 contra el pin de Terraform ANTES de instalar.
#   * Comprueba la version instalada contra la version fijada.
#   * Valida la configuracion con `amazon-cloudwatch-agent-ctl -a fetch-config`
#     de la version instalada (si el JSON es invalido, no arranca).
#   * Limita memoria y tiempo de parada con un drop-in de systemd.
#   * NO es fatal: cualquier fallo devuelve != 0 y el bootstrap del backend continua.
#   * No imprime valores sensibles: solo rutas, versiones y estados.
#
# La autenticidad del paquete se fija por dos vias independientes:
#   1) SHA-256 pinneado en infra/terraform/agents/cloudwatch-agent.lock.json.
#   2) Firma GPG oficial verificada en CI con `gpg --verify` y huella exacta.
# En la instancia no se importa la clave porque no hay salida a Internet: el
# `--nogpgcheck` de dnf es aceptable SOLO por el pin SHA-256 verificado antes.

instalar_agente_cloudwatch() {
  local uri="${AGENTE_URI:-}"
  local sha_esperado="${AGENTE_SHA:-}"
  local version_esperada="${AGENTE_VERSION:-}"
  local servicio="${SERVICIO:-nexum-backend}"
  local log_group="${LOG_GROUP:-/nexum/h08i/backend}"
  local dir_agente="${DIR_AGENTE:-/opt/aws/amazon-cloudwatch-agent}"
  local dir_systemd="${DIR_SYSTEMD:-/etc/systemd/system}"
  local dir_trabajo="${DIR_TRABAJO:-/var/tmp}"
  local rpm="$dir_trabajo/amazon-cloudwatch-agent.rpm"
  local ctl="$dir_agente/bin/amazon-cloudwatch-agent-ctl"
  local config="$dir_agente/etc/amazon-cloudwatch-agent.json"
  local dropin="$dir_systemd/amazon-cloudwatch-agent.service.d/limites.conf"
  local intento token instancia calculado version_instalada

  if [[ -z "$uri" || -z "$sha_esperado" || -z "$version_esperada" ]]; then
    printf '%s\n' "[agente][WARN] pin incompleto (uri/sha/version); no se instala"
    return 1
  fi

  if [[ "$uri" != s3://* ]]; then
    printf '%s\n' "[agente][WARN] el RPM debe venir de S3 (gateway endpoint); recibido: $uri"
    return 1
  fi

  if [[ ! "$sha_esperado" =~ ^[0-9a-f]{64}$ ]]; then
    printf '%s\n' "[agente][WARN] SHA-256 con formato invalido"
    return 1
  fi

  if [[ ! "$version_esperada" =~ ^[0-9A-Za-z._-]+$ ]]; then
    printf '%s\n' "[agente][WARN] version esperada con formato invalido"
    return 1
  fi

  command -v timeout >/dev/null 2>&1 || { printf '%s\n' "[agente][WARN] falta timeout"; return 1; }
  command -v sha256sum >/dev/null 2>&1 || { printf '%s\n' "[agente][WARN] falta sha256sum"; return 1; }
  command -v curl >/dev/null 2>&1 || { printf '%s\n' "[agente][WARN] falta curl (IMDSv2)"; return 1; }

  # 1. Descarga acotada: 3 intentos, 120 s por intento. Sin reintentos infinitos.
  for intento in 1 2 3; do
    if timeout 120 aws s3 cp --only-show-errors "$uri" "$rpm" >/dev/null 2>&1; then
      break
    fi
    if [[ "$intento" -eq 3 ]]; then
      printf '%s\n' "[agente][WARN] no se pudo descargar el RPM desde S3 tras 3 intentos"
      rm -f "$rpm" 2>/dev/null || true
      return 1
    fi
    sleep 2
  done

  if [[ ! -s "$rpm" ]]; then
    printf '%s\n' "[agente][WARN] el RPM descargado esta vacio"
    return 1
  fi

  calculado="$(sha256sum "$rpm" 2>/dev/null | awk '{print $1}')" || return 1
  if [[ "$calculado" != "$sha_esperado" ]]; then
    printf '%s\n' "[agente][WARN] SHA-256 del RPM no coincide; se descarta"
    rm -f "$rpm" 2>/dev/null || true
    return 1
  fi
  printf '%s\n' "[agente] RPM verificado: $calculado"

  # 2. Instalacion local sin repositorios (no hay NAT). Si falta una dependencia,
  #    dnf falla y el agente queda inactivo; el backend no se ve afectado.
  if ! timeout 300 dnf install -y --disablerepo='*' --nogpgcheck "$rpm" >/dev/null 2>&1; then
    printf '%s\n' "[agente][WARN] dnf no pudo instalar el RPM local"
    rm -f "$rpm" 2>/dev/null || true
    return 1
  fi
  rm -f "$rpm" 2>/dev/null || true

  version_instalada="$(rpm -q --qf '%{VERSION}' amazon-cloudwatch-agent 2>/dev/null)" || return 1
  if [[ "$version_instalada" != "$version_esperada" ]]; then
    printf '%s\n' "[agente][WARN] version instalada '$version_instalada' distinta de '$version_esperada'"
    return 1
  fi

  if [[ ! -x "$ctl" ]]; then
    printf '%s\n' "[agente][WARN] falta $ctl tras la instalacion"
    return 1
  fi

  # 3. Identidad de la instancia por IMDSv2, para separar los streams de las 2 EC2.
  token="$(curl -fsS -X PUT --max-time 2 -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token 2>/dev/null)" || return 1
  instancia="$(curl -fsS --max-time 2 -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/instance-id 2>/dev/null)" || return 1
  if [[ ! "$instancia" =~ ^i-[0-9a-f]{8,17}$ ]]; then
    printf '%s\n' "[agente][WARN] instance-id invalido desde IMDS"
    return 1
  fi

  # 4. Configuracion: archivo JSON del backend, con campos de primer nivel.
  #    El agente publica cada linea TAL CUAL como mensaje del evento; por eso los
  #    metric filters (`$.event`, `$.status`, `$.build_version`) funcionan sobre
  #    el JSON del archivo. NO se usa `log_format`: ese campo no existe en el
  #    esquema oficial de la version fijada
  #    (translator/config/schema.json v1.300075.0, `additionalProperties: false`)
  #    y `fetch-config` rechazaria la configuracion completa.
  if ! install -d -m 0755 "$dir_agente/etc"; then
    return 1
  fi
  if ! cat > "$config" <<JSON
{
  "agent": {
    "metrics_collection_interval": 60,
    "run_as_user": "root",
    "usage_data": false
  },
  "logs": {
    "force_flush_interval": 5,
    "logs_collected": {
      "files": {
        "collect_list": [
          {
            "file_path": "/var/log/nexum/backend.log",
            "log_group_name": "$log_group",
            "log_stream_name": "$instancia"
          }
        ]
      }
    }
  }
}
JSON
  then
    printf '%s\n' "[agente][WARN] no se pudo escribir la configuracion"
    return 1
  fi

  # 5. Limites del agente: memoria acotada en una instancia de 1 GiB.
  if ! install -d -m 0755 "$dir_systemd/amazon-cloudwatch-agent.service.d"; then
    return 1
  fi
  if ! cat > "$dropin" <<UNIT
[Service]
MemoryMax=256M
TimeoutStopSec=15
UNIT
  then
    printf '%s\n' "[agente][WARN] no se pudo escribir el drop-in de limites"
    return 1
  fi
  systemctl daemon-reload >/dev/null 2>&1 || return 1

  # 6. `fetch-config` valida el JSON con la version exacta instalada y lo aplica.
  if ! "$ctl" -a fetch-config -m ec2 -s -c "file:$config" >/dev/null 2>&1; then
    printf '%s\n' "[agente][WARN] fetch-config rechazo la configuracion"
    return 1
  fi
  systemctl enable amazon-cloudwatch-agent >/dev/null 2>&1 || return 1
  systemctl restart amazon-cloudwatch-agent >/dev/null 2>&1 || return 1
  systemctl is-active --quiet amazon-cloudwatch-agent || return 1

  printf '%s\n' "[agente] CloudWatch agent activo: /var/log/nexum/backend.log -> $log_group stream=$instancia"
  return 0
}
