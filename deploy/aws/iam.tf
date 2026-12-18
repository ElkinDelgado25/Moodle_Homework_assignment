locals {
  github_sub = var.github_subject_prefix != "" ? var.github_subject_prefix : "repo:${var.github_repository}"
}

# --- Rol de la EC2: permite que AWS Systems Manager (SSM) ejecute comandos en la instancia ---

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "instance" {
  name               = "moodle-mcp-instance"
  description        = "Rol de la EC2 de moodle-mcp (agente SSM)"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "instance_ssm" {
  role       = aws_iam_role.instance.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "instance" {
  name = "moodle-mcp-instance"
  role = aws_iam_role.instance.name
}

# --- Rol de GitHub Actions (OIDC): sin claves de larga duración ni SSH ---

# El proveedor OIDC de GitHub ya existe en la cuenta: se consulta, no se crea.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

data "aws_iam_policy_document" "github_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    # Solo este repositorio. Con "environment:" en el job, GitHub emite el sub del entorno (no el de la
    # rama), así que se aceptan ambos; el job además solo corre en la rama (if) y el entorno
    # debería restringirse a esa rama en Settings > Environments.
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values = [
        "${local.github_sub}:ref:refs/heads/${var.github_branch}",
        "${local.github_sub}:environment:${var.github_environment}",
      ]
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  name                 = "moodle-mcp-github-deploy"
  description          = "Despliegue de moodle-mcp desde GitHub Actions por SSM"
  assume_role_policy   = data.aws_iam_policy_document.github_assume.json
  max_session_duration = 3600
}

data "aws_caller_identity" "current" {}

data "aws_iam_policy_document" "github_deploy" {
  # DescribeInstances no admite restricción por recurso.
  statement {
    sid       = "BuscarInstancia"
    actions   = ["ec2:DescribeInstances"]
    resources = ["*"]
  }

  # Solo esta instancia y solo el documento de shell.
  statement {
    sid     = "EnviarComando"
    actions = ["ssm:SendCommand"]
    resources = [
      "arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}:instance/${aws_instance.mcp.id}",
      "arn:aws:ssm:${var.region}::document/AWS-RunShellScript",
    ]
  }

  # Estas lecturas no admiten restricción útil por recurso.
  statement {
    sid       = "LeerResultado"
    actions   = ["ssm:GetCommandInvocation", "ssm:ListCommandInvocations"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "github_deploy" {
  name   = "desplegar-por-ssm"
  role   = aws_iam_role.github_deploy.id
  policy = data.aws_iam_policy_document.github_deploy.json
}
