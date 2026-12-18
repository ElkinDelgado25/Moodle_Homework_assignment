output "public_ip" {
  description = "IP elástica del servidor."
  value       = aws_eip.mcp.public_ip
}

output "public_host" {
  description = "Nombre público con HTTPS: la IP con guiones + .sslip.io."
  value       = "${replace(aws_eip.mcp.public_ip, ".", "-")}.sslip.io"
}

output "mcp_url" {
  description = "URL del conector para claude.ai."
  value       = "https://${replace(aws_eip.mcp.public_ip, ".", "-")}.sslip.io/mcp"
}

output "ssh_command" {
  description = "Comando para entrar por SSH."
  value       = "ssh -i ${trimsuffix(var.ssh_public_key_path, ".pub")} ubuntu@${aws_eip.mcp.public_ip}"
}

output "github_deploy_role_arn" {
  description = "ARN del rol que asume GitHub Actions (guardarlo en la variable AWS_DEPLOY_ROLE_ARN)."
  value       = aws_iam_role.github_deploy.arn
}
