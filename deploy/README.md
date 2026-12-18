# Despliegue en AWS (EC2 + Docker + Caddy)

Publica el servidor MCP por HTTPS sin comprar dominio: Caddy obtiene un certificado de Let's Encrypt para `<IP-con-guiones>.sslip.io` (sslip.io resuelve ese nombre a la IP). La URL resultante se añade en claude.ai como conector personalizado.

## Requisitos

- Cuenta de AWS y sesión iniciada en la CLI (`aws login` o `aws configure`; Terraform usa esas credenciales).
- `terraform` >= 1.5, `ssh`, `rsync` y `curl` en tu máquina.
- Clave SSH dedicada:

  ```bash
  ssh-keygen -t ed25519 -f ~/.ssh/moodle-mcp
  ```

## 1. Crear la infraestructura

```bash
cd deploy/aws
cp terraform.tfvars.example terraform.tfvars   # edita ssh_allowed_cidr
terraform init
terraform plan  -var "ssh_allowed_cidr=$(curl -s https://checkip.amazonaws.com)/32"
terraform apply -var "ssh_allowed_cidr=$(curl -s https://checkip.amazonaws.com)/32"
```

Crea una instancia Ubuntu 24.04 (`t3.medium`, disco gp3 cifrado de 20 GB), una IP elástica y un security group con 80/443 abiertos y SSH solo desde tu IP. Si tu IP cambia, vuelve a ejecutar `apply` con la nueva.

## 2. Desplegar

```bash
deploy/deploy.sh
# o con otra instancia de Moodle / otra clave:
MOODLE_URL=https://mi.moodle.edu/ SSH_KEY=~/.ssh/otra deploy/deploy.sh
```

El script espera a cloud-init, sincroniza el código, crea `deploy/.env` en el servidor la primera vez (con `MOODLE_SERVER_SECRET_KEY` generada allí; no se sobrescribe después), levanta los contenedores y comprueba `https://<host>/healthz`. `GET https://<host>/version` devuelve `{"commit", "version"}` (el commit sale de `MOODLE_GIT_SHA`, fijado en el build con `GIT_SHA`); el script lo consulta y avisa si no coincide con el commit local. Al final imprime la URL del conector.

## 3. Añadir el conector en claude.ai

Ajustes → Conectores → Añadir conector personalizado → URL `https://<host>/mcp` (la imprime `deploy.sh`, o `terraform output mcp_url`). Claude abrirá la página `/login` del servidor para que introduzcas tus credenciales de Moodle.

## Despliegue automático (GitHub Actions)

Cada `push` a la rama `moodle-mcp-on-cloud` (salvo cambios solo en `*.md` o `docs/`) ejecuta `.github/workflows/deploy-ec2.yml`: construye y prueba la imagen en el runner y, si todo pasa, despliega en la EC2. No hay claves de AWS en GitHub (el workflow asume un rol por OIDC) ni se abre SSH (el despliegue viaja por AWS SSM Run Command).

Configuración, una sola vez:

```bash
# 1. Crea el rol de GitHub y el perfil SSM de la EC2 (cambio aditivo: la instancia se actualiza in-place)
terraform -chdir=deploy/aws apply -var "ssh_allowed_cidr=$(curl -s https://checkip.amazonaws.com)/32"

# 2. Guarda el ARN del rol como secreto del repositorio (así el número de cuenta no sale en los logs públicos)
gh secret set AWS_DEPLOY_ROLE_ARN --body "$(terraform -chdir=deploy/aws output -raw github_deploy_role_arn)"
# opcional si no usas us-east-1:  gh variable set AWS_REGION --body <región>
```

3. En GitHub, Settings → Environments, crea `production`. Es opcional añadir reglas de aprobación; conviene restringir el entorno a la rama `moodle-mcp-on-cloud`. El rol de AWS acepta el `sub` de ese entorno (`github_environment`) y el de la rama (`github_branch`) solo para `github_repository`.
4. El primer despliegue debe ser manual con `deploy/deploy.sh`: crea `deploy/.env` en el servidor. El workflow nunca crea ni toca ese archivo y `deploy/remote-update.sh` aborta si no existe.

Cómo funciona: el job `deploy` localiza la instancia por la etiqueta `Name=moodle-mcp` (estado `running`), enmascara su ID e IP en los registros y manda por SSM un comando que descarga `deploy/remote-update.sh` de ese mismo commit. El script baja el código del commit, lo sincroniza en `/opt/moodle-mcp` (con las exclusiones de `deploy.sh` y protegiendo `deploy/.env`), ejecuta `GIT_SHA=<sha> docker compose up -d --build`, espera a que `app` esté `healthy` y comprueba `/version`. Por último el runner consulta `https://<host>/version` y `/healthz` desde fuera y falla si el commit no coincide.

Rollback: `workflow_dispatch` despliega el último commit de la rama, no uno anterior. Para volver atrás, revierte el commit (`git revert <sha>` y push); el workflow desplegará la reversión. A mano también puedes ejecutar en el servidor `sudo bash deploy/remote-update.sh <propietario/repo> <sha>` con el SHA completo de un commit anterior.

## Operación

```bash
ssh -i ~/.ssh/moodle-mcp ubuntu@<IP>          # terraform output ssh_command
cd /opt/moodle-mcp/deploy
docker compose logs -f app                    # logs de la aplicación
docker compose logs -f caddy                  # logs del proxy / certificados
docker compose ps
```

Actualizar: vuelve a ejecutar `deploy/deploy.sh` (reconstruye la imagen; los datos de `/data` y el secreto se conservan).

## Variables opcionales

`deploy/deploy.sh` acepta estas variables de entorno (por defecto, los valores indicados):

- `REMOTE_DIR` (`/opt/moodle-mcp`): carpeta del código en el servidor.
- `SSH_USER` (`ubuntu`): usuario SSH de la instancia.
- `MOODLE_URL`: Moodle al que se conecta el servidor.

Los ajustes de la aplicación se definen en `deploy/.env` del servidor (ver `.env.example`): `APP_MEM_LIMIT` (`2500m`), `APP_MEMSWAP_LIMIT` (`3g`), `APP_CPUS` (`1.8`), `APP_SHM_SIZE` (`1gb`) y `DOCKER_MTU` (`1400`).

## Apagar y no pagar

- Pausar (conserva datos y IP): `aws ec2 stop-instances --instance-ids <id>`. El disco (~2 USD/mes) y la IP elástica sin instancia en marcha (~3,6 USD/mes) siguen cobrándose.
- Borrar todo: `cd deploy/aws && terraform destroy -var "ssh_allowed_cidr=..."`. Se pierden los datos del volumen; la próxima IP será otra, así que cambiará el host y habrá que volver a añadir el conector.

## Coste aproximado (us-east-1)

| Concepto | Mensual |
| --- | --- |
| t3.medium (0,0416 USD/h, encendida 24/7) | ~30 USD |
| Disco gp3 20 GB | ~1,6 USD |
| IPv4 pública / IP elástica (0,005 USD/h) | ~3,6 USD |
| Total | ~35 USD |

Apagada, solo pagas disco e IP (~5 USD). Los precios pueden variar: revísalos en la calculadora de AWS.

## Notas

- Let's Encrypt limita certificados por dominio exacto; sslip.io está en la Public Suffix List, así que no compartes cupo con otros. Si falla, Caddy prueba ZeroSSL solo.
- `ignore_changes = [ami]` (en `deploy/aws/main.tf`) hace que una AMI nueva no recree la instancia (se perderían los datos del volumen). Las actualizaciones del sistema llegan por unattended-upgrades.
- Chromium corre como usuario no root (`pwuser`). Playwright lo lanza con `--no-sandbox` por defecto (el sandbox necesita user namespaces, bloqueados por el seccomp de Docker); el aislamiento lo da el contenedor.
- `terraform.tfstate` contiene datos de tu cuenta: no lo subas al repositorio (ya está en `deploy/aws/.gitignore`).
