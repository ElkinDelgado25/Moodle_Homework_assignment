variable "region" {
  description = "Región de AWS donde se crea el servidor."
  type        = string
  default     = "us-east-1"
}

variable "instance_type" {
  description = "Tipo de instancia EC2 (Chromium necesita al menos 4 GB de RAM)."
  type        = string
  default     = "t3.medium"
}

variable "ssh_public_key_path" {
  description = "Ruta de la clave pública SSH (ssh-keygen -t ed25519 -f ~/.ssh/moodle-mcp)."
  type        = string
  default     = "~/.ssh/moodle-mcp.pub"
}

variable "ssh_allowed_cidr" {
  description = "CIDR autorizado para SSH, normalmente tu IP pública: \"1.2.3.4/32\". Sin valor por defecto a propósito."
  type        = string

  validation {
    condition     = can(cidrhost(var.ssh_allowed_cidr, 0)) && var.ssh_allowed_cidr != "0.0.0.0/0"
    error_message = "Indica un CIDR válido y distinto de 0.0.0.0/0, por ejemplo \"1.2.3.4/32\"."
  }
}

variable "volume_size" {
  description = "Tamaño del disco raíz en GB (gp3)."
  type        = number
  default     = 20
}

variable "github_repository" {
  description = "Repositorio de GitHub (propietario/nombre) autorizado a asumir el rol de despliegue."
  type        = string
  default     = "ElkinDelgado25/Moodle_Homework_assignment"
}

variable "github_subject_prefix" {
  description = <<-EOT
    Prefijo del claim sub del token OIDC de GitHub. Los repositorios con "sujeto inmutable" lo emiten con
    los IDs numericos (repo:propietario@ID/nombre@ID), que no se pueden suplantar renombrando cuentas.
    Se consulta con: gh api repos/<propietario>/<nombre>/actions/oidc/customization/sub (sub_claim_prefix).
    Vacio = formato clasico "repo:<github_repository>".
  EOT
  type        = string
  default     = "repo:ElkinDelgado25@217695428/Moodle_Homework_assignment@1400019495"
}

variable "github_branch" {
  description = "Rama de GitHub desde la que se permite desplegar."
  type        = string
  default     = "moodle-mcp-on-cloud"
}

variable "github_environment" {
  description = "Environment de GitHub del job de despliegue (su sub OIDC también se acepta)."
  type        = string
  default     = "production"
}
