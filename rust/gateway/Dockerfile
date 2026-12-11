# syntax=docker/dockerfile:1
# Rust gateway image. Build context: rust/gateway
#   docker build -t tollms-gateway-rs:dev rust/gateway
# Reproducible via pinned minor base tags; digest pinning is a follow-up.

FROM rust:1.100-slim-bookworm@sha256:e7e97f5b70b6b2ddad4aa07a235d2cf56863618ea254483aebf9e93fbac6f3bc AS builder
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/target \
    cargo build --release --locked \
 && cp target/release/gateway /usr/local/bin/gateway

FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e AS runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --no-create-home gateway
COPY --from=builder /usr/local/bin/gateway /usr/local/bin/gateway
USER gateway
EXPOSE 8000
# config.rs: bind address is BIND_ADDR (default 0.0.0.0:8000).
ENV BIND_ADDR=0.0.0.0:8000
CMD ["/usr/local/bin/gateway"]
