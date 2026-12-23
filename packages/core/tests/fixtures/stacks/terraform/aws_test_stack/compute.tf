resource "aws_security_group" "api" {
  name   = "test-api"
  vpc_id = aws_vpc.main.id

  ingress {
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "api" {
  count                  = var.api_count
  ami                    = "ami-0f58b397bc5c1f2e8"
  instance_type          = "t3.medium"
  subnet_id              = count.index % 2 == 0 ? aws_subnet.private_a.id : aws_subnet.private_b.id
  vpc_security_group_ids = [aws_security_group.api.id]

  root_block_device {
    volume_type = "gp3"
    volume_size = 30
  }

  tags = { Name = "api-${count.index}" }
}

resource "aws_security_group" "alb" {
  name   = "test-alb"
  vpc_id = aws_vpc.main.id

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_lb" "edge" {
  name               = "test-edge"
  load_balancer_type = "application"
  subnets            = [aws_subnet.public_a.id, aws_subnet.public_b.id]
  security_groups    = [aws_security_group.alb.id]
}

resource "aws_lb_target_group" "api" {
  name     = "test-api"
  port     = 8000
  protocol = "HTTP"
  vpc_id   = aws_vpc.main.id
}

resource "aws_lb_target_group_attachment" "api" {
  count            = var.api_count
  target_group_arn = aws_lb_target_group.api.arn
  target_id        = aws_instance.api[count.index].id
}
