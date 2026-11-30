FROM node:24
RUN apt-get update && apt-get install -y curl && rm -rf /var/lib/apt/lists/*
RUN npm install -g --before=2026-07-31T10:22:54Z openclaw@2026.7.1
WORKDIR /root
CMD ["tail", "-f", "/dev/null"]
