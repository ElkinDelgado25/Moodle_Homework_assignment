#!/bin/bash
# cloud-init: prepara Ubuntu 24.04 para ejecutar la pila Docker de moodle-mcp.
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive

# Swap de 2 GB (Chromium + compilaciones en una maquina de 4 GB).
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
swapon -a || true

apt-get update
apt-get install -y ca-certificates curl gnupg rsync unattended-upgrades

# Actualizaciones de seguridad desatendidas.
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
CONF

# Docker Engine + plugin compose desde el repositorio oficial de Docker.
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
usermod -aG docker ubuntu

# Carpeta del despliegue (deploy.sh sincroniza aqui el codigo).
mkdir -p /opt/moodle-mcp
chown ubuntu:ubuntu /opt/moodle-mcp
