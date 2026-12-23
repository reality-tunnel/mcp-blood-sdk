//! The bench server on the official Rust SDK.
use rmcp::{
    handler::server::wrapper::Parameters,
    schemars, tool, tool_router,
    transport::streamable_http_server::{
        session::local::LocalSessionManager, StreamableHttpServerConfig, StreamableHttpService,
    },
};

#[derive(serde::Deserialize, schemars::JsonSchema)]
struct Args {
    a: i64,
    b: i64,
}

#[derive(Clone)]
struct Bench;

#[tool_router(server_handler)]
impl Bench {
    #[tool(description = "Adds two integers")]
    fn add(&self, Parameters(Args { a, b }): Parameters<Args>) -> String {
        (a + b).to_string()
    }
    #[tool(description = "Waits 100 ms, then adds")]
    async fn wait(&self, Parameters(Args { a, b }): Parameters<Args>) -> String {
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
        (a + b).to_string()
    }
}

#[tokio::main]
async fn main() {
    let port = std::env::args().nth(1).unwrap();
    let config = StreamableHttpServerConfig::default().with_legacy_session_mode(false).with_json_response(true);
    let service = StreamableHttpService::new(|| Ok(Bench), LocalSessionManager::default().into(), config);
    let app = axum::Router::new().route_service("/mcp", service);
    let listener = tokio::net::TcpListener::bind(format!("127.0.0.1:{port}")).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}
