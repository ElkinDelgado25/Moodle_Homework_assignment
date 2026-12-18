provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project = "moodle-mcp"
    }
  }
}

# Ubuntu 24.04 LTS (amd64) más reciente publicado por Canonical.
data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"]

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

data "aws_vpc" "default" {
  default = true
}

resource "aws_security_group" "mcp" {
  name_prefix = "moodle-mcp-"
  description = "Moodle MCP: HTTP/HTTPS publicos, SSH restringido"
  vpc_id      = data.aws_vpc.default.id

  tags = {
    Name = "moodle-mcp"
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_vpc_security_group_ingress_rule" "http" {
  security_group_id = aws_security_group.mcp.id
  description       = "HTTP (desafio ACME de Lets Encrypt y redireccion a HTTPS)"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  security_group_id = aws_security_group.mcp.id
  description       = "HTTPS (claude.ai y navegadores)"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "https_quic" {
  security_group_id = aws_security_group.mcp.id
  description       = "HTTP/3 (QUIC)"
  ip_protocol       = "udp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.mcp.id
  description       = "SSH solo desde la IP autorizada"
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = var.ssh_allowed_cidr
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.mcp.id
  description       = "Todo el trafico saliente"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_key_pair" "mcp" {
  key_name_prefix = "moodle-mcp-"
  public_key      = file(pathexpand(var.ssh_public_key_path))
}

resource "aws_instance" "mcp" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  key_name               = aws_key_pair.mcp.key_name
  vpc_security_group_ids = [aws_security_group.mcp.id]
  iam_instance_profile   = aws_iam_instance_profile.instance.name

  user_data                   = file("${path.module}/user_data.sh")
  user_data_replace_on_change = false

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required" # IMDSv2 obligatorio
    http_put_response_hop_limit = 2          # los contenedores Docker alcanzan IMDS con un salto extra
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.volume_size
    encrypted             = true
    delete_on_termination = true
  }

  tags = {
    Name = "moodle-mcp"
  }

  lifecycle {
    # Una AMI nueva no debe recrear el servidor (perderia el volumen de datos); se actualiza a mano.
    ignore_changes = [ami]
  }
}

resource "aws_eip" "mcp" {
  domain = "vpc"

  tags = {
    Name = "moodle-mcp"
  }
}

resource "aws_eip_association" "mcp" {
  instance_id   = aws_instance.mcp.id
  allocation_id = aws_eip.mcp.id
}
