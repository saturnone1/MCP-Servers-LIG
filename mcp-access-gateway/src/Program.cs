using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.AspNetCore.Http.Features;

var accessKey = Environment.GetEnvironmentVariable("MCP_GATEWAY_API_KEY");
if (string.IsNullOrWhiteSpace(accessKey) || accessKey.Length < 32)
    throw new InvalidOperationException("Set MCP_GATEWAY_API_KEY to a random value of at least 32 characters.");
var accessKeyHash = SHA256.HashData(Encoding.UTF8.GetBytes(accessKey));
var maxBodyBytes = ReadPositiveInt("MCP_MAX_REQUEST_BODY_BYTES", 1024 * 1024);
var maxConcurrentPerBackend = ReadPositiveInt("MCP_MAX_CONCURRENT_REQUESTS_PER_BACKEND", 8);
var queueTimeout = TimeSpan.FromSeconds(ReadPositiveInt("MCP_QUEUE_TIMEOUT_SECONDS", 10));
var builder = WebApplication.CreateBuilder(args);
builder.WebHost.UseUrls(Environment.GetEnvironmentVariable("ASPNETCORE_URLS") ?? "http://0.0.0.0:8080");
builder.WebHost.ConfigureKestrel(options => options.Limits.MaxRequestBodySize = maxBodyBytes);
builder.Services.AddHttpClient("proxy", client => client.Timeout = Timeout.InfiniteTimeSpan)
    .ConfigurePrimaryHttpMessageHandler(() => new SocketsHttpHandler
    {
        ConnectTimeout = TimeSpan.FromSeconds(10),
        PooledConnectionLifetime = TimeSpan.FromMinutes(10),
        PooledConnectionIdleTimeout = TimeSpan.FromMinutes(2),
        MaxConnectionsPerServer = 256,
        EnableMultipleHttp2Connections = true,
        AllowAutoRedirect = false,
        UseCookies = false
    });
var app = builder.Build();

var routes = new Dictionary<string, Route>(StringComparer.OrdinalIgnoreCase)
{
    ["confluence"] = new("confluence", Environment.GetEnvironmentVariable("CONFLUENCE_MCP_URL") ?? "http://mcp-confluence:8080", maxConcurrentPerBackend),
    ["gitlab"] = new("gitlab", Environment.GetEnvironmentVariable("GITLAB_MCP_URL") ?? "http://mcp-gitlab:8080", maxConcurrentPerBackend),
    ["kubernetes"] = new("kubernetes", Environment.GetEnvironmentVariable("KUBERNETES_MCP_URL") ?? "http://mcp-kubernetes:8080", maxConcurrentPerBackend),
    ["harbor"] = new("harbor", Environment.GetEnvironmentVariable("HARBOR_MCP_URL") ?? "http://mcp-harbor:8080", maxConcurrentPerBackend),
    ["xwiki"] = new("xwiki", Environment.GetEnvironmentVariable("XWIKI_MCP_URL") ?? "http://mcp-xwiki:8080", maxConcurrentPerBackend)
};

var enabledBackends = Environment.GetEnvironmentVariable("MCP_ENABLED_BACKENDS");
if (enabledBackends is not null)
{
    var enabled = enabledBackends.Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries)
        .ToHashSet(StringComparer.OrdinalIgnoreCase);
    if (enabled.Count == 0 || enabled.Any(name => !routes.ContainsKey(name)))
        throw new InvalidOperationException("MCP_ENABLED_BACKENDS must name at least one known backend.");
    foreach (var name in routes.Keys.Where(name => !enabled.Contains(name)).ToArray()) routes.Remove(name);
}

app.Run(async context =>
{
    if (context.Request.Path.Equals("/livez", StringComparison.OrdinalIgnoreCase))
    {
        await context.Response.WriteAsJsonAsync(new { status = "alive", access = "authenticated", routes = routes.Keys });
        return;
    }
    if (context.Request.Path.Equals("/readyz", StringComparison.OrdinalIgnoreCase) ||
        context.Request.Path.Equals("/healthz", StringComparison.OrdinalIgnoreCase))
    {
        var states = await Task.WhenAll(routes.Values.Select(CheckBackendAsync));
        var readyCount = states.Count(x => x.Ready);
        context.Response.StatusCode = readyCount > 0 ? StatusCodes.Status200OK : StatusCodes.Status503ServiceUnavailable;
        await context.Response.WriteAsJsonAsync(new
        {
            status = readyCount == states.Length ? "ready" : readyCount > 0 ? "degraded" : "unavailable",
            access = "authenticated",
            backends = states.ToDictionary(x => x.Name, x => x.Ready)
        });
        return;
    }

    if (context.Request.Headers.Authorization.Count != 1 ||
        !AuthenticationHeaderValue.TryParse(context.Request.Headers.Authorization[0], out var authorization) ||
        !authorization.Scheme.Equals("Bearer", StringComparison.OrdinalIgnoreCase) ||
        string.IsNullOrEmpty(authorization.Parameter) ||
        !CryptographicOperations.FixedTimeEquals(accessKeyHash,
            SHA256.HashData(Encoding.UTF8.GetBytes(authorization.Parameter))))
    {
        context.Response.StatusCode = StatusCodes.Status401Unauthorized;
        context.Response.Headers.WWWAuthenticate = "Bearer";
        await context.Response.WriteAsJsonAsync(new { error = "A gateway bearer token is required." });
        return;
    }

    var started = DateTimeOffset.UtcNow;
    var requestId = context.TraceIdentifier;
    McpOperation operation = new(null, null);
    var segments = context.Request.Path.Value?.Trim('/').Split('/', 2, StringSplitOptions.RemoveEmptyEntries) ?? [];
    if (segments.Length == 0 || !routes.TryGetValue(segments[0], out var route))
    {
        context.Response.StatusCode = StatusCodes.Status404NotFound;
        await context.Response.WriteAsJsonAsync(new { error = "Use /confluence/mcp, /gitlab/mcp, /kubernetes/mcp, /harbor/mcp, or /xwiki/mcp." });
        return;
    }

    var suffix = segments.Length == 1 ? "/mcp" : "/" + segments[1];
    if (suffix != "/mcp" && suffix != "/mcp/")
    {
        context.Response.StatusCode = StatusCodes.Status404NotFound;
        return;
    }

    const string user = "shared";

    using var queueCts = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted);
    queueCts.CancelAfter(queueTimeout);
    try
    {
        await route.Slots.WaitAsync(queueCts.Token);
    }
    catch (OperationCanceledException) when (!context.RequestAborted.IsCancellationRequested)
    {
        context.Response.StatusCode = StatusCodes.Status503ServiceUnavailable;
        context.Response.Headers.RetryAfter = "1";
        Audit("overloaded", user, route.Name, context.Request, operation, 503, started, requestId, "Backend concurrency queue timed out.");
        await context.Response.WriteAsJsonAsync(new { error = "MCP backend is busy. Retry shortly." });
        return;
    }

    try
    {
        var target = route.BaseUrl.TrimEnd('/') + suffix + context.Request.QueryString;
        using var upstream = new HttpRequestMessage(new HttpMethod(context.Request.Method), target);
        var connectionHeaders = context.Request.Headers.Connection
            .SelectMany(value => (value ?? "").Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries))
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        foreach (var header in context.Request.Headers)
        {
            if (IsRequestHeaderBlocked(header.Key) || connectionHeaders.Contains(header.Key)) continue;
            upstream.Headers.TryAddWithoutValidation(header.Key, header.Value.ToArray());
        }
        if (route.Name == "gitlab" && !connectionHeaders.Contains("X-GitLab-Token") && context.Request.Headers.TryGetValue("X-GitLab-Token", out var gitlabToken) && gitlabToken.Count == 1)
            upstream.Headers.TryAddWithoutValidation("X-GitLab-Token", gitlabToken[0]);
        upstream.Headers.TryAddWithoutValidation("X-Mcp-User", user);
        if (context.Features.Get<IHttpRequestBodyDetectionFeature>()?.CanHaveBody == true)
        {
            byte[] bytes;
            try { bytes = await ReadBodyAsync(context.Request, maxBodyBytes, context.RequestAborted); }
            catch (RequestTooLargeException)
            {
                context.Response.StatusCode = StatusCodes.Status413PayloadTooLarge;
                Audit("denied", user, route.Name, context.Request, operation, 413, started, requestId, $"Request body exceeds {maxBodyBytes} bytes.");
                return;
            }
            catch (BadHttpRequestException ex) when (ex.StatusCode == StatusCodes.Status413PayloadTooLarge)
            {
                context.Response.StatusCode = StatusCodes.Status413PayloadTooLarge;
                Audit("denied", user, route.Name, context.Request, operation, 413, started, requestId, $"Request body exceeds {maxBodyBytes} bytes.");
                return;
            }
            operation = ReadMcpOperation(bytes);
            upstream.Content = new ByteArrayContent(bytes);
            if (!string.IsNullOrWhiteSpace(context.Request.ContentType))
            {
                if (!MediaTypeHeaderValue.TryParse(context.Request.ContentType, out var contentType))
                {
                    context.Response.StatusCode = StatusCodes.Status400BadRequest;
                    Audit("denied", user, route.Name, context.Request, operation, 400, started, requestId, "Invalid Content-Type header.");
                    await context.Response.WriteAsJsonAsync(new { error = "Invalid Content-Type header." });
                    return;
                }
                upstream.Content.Headers.ContentType = contentType;
            }
        }

        var client = context.RequestServices.GetRequiredService<IHttpClientFactory>().CreateClient("proxy");
        using var response = await client.SendAsync(upstream, HttpCompletionOption.ResponseHeadersRead, context.RequestAborted);
        if ((int)response.StatusCode is >= 300 and < 400)
        {
            context.Response.StatusCode = StatusCodes.Status502BadGateway;
            Audit("denied", user, route.Name, context.Request, operation, 502, started, requestId, "Backend redirects are not supported.");
            return;
        }
        context.Response.StatusCode = (int)response.StatusCode;
        var responseConnectionHeaders = response.Headers.Connection
            .SelectMany(value => value.Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries))
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        foreach (var header in response.Headers)
            if (!IsHopByHopHeader(header.Key) && !responseConnectionHeaders.Contains(header.Key) && !header.Key.Equals("Set-Cookie", StringComparison.OrdinalIgnoreCase)) context.Response.Headers[header.Key] = header.Value.ToArray();
        foreach (var header in response.Content.Headers)
            if (!IsHopByHopHeader(header.Key) && !responseConnectionHeaders.Contains(header.Key)) context.Response.Headers[header.Key] = header.Value.ToArray();
        context.Response.Headers.Remove("transfer-encoding");
        Audit("allowed", user, route.Name, context.Request, operation, context.Response.StatusCode, started, requestId);
        await response.Content.CopyToAsync(context.Response.Body, context.RequestAborted);
    }
    catch (OperationCanceledException) when (context.RequestAborted.IsCancellationRequested)
    {
        Audit("cancelled", user, route.Name, context.Request, operation, 499, started, requestId);
    }
    catch (Exception ex)
    {
        Audit("error", user, route.Name, context.Request, operation, 502, started, requestId, ex.GetType().Name);
        if (!context.Response.HasStarted)
        {
            context.Response.StatusCode = StatusCodes.Status502BadGateway;
            await context.Response.WriteAsJsonAsync(new { error = "MCP backend unavailable." });
        }
    }
    finally
    {
        route.Slots.Release();
    }
});
app.Run();

static int ReadPositiveInt(string name, int fallback)
{
    var raw = Environment.GetEnvironmentVariable(name);
    return int.TryParse(raw, out var value) && value > 0 ? value : fallback;
}

static async Task<byte[]> ReadBodyAsync(HttpRequest request, int maxBytes, CancellationToken cancellationToken)
{
    if (request.ContentLength > maxBytes) throw new RequestTooLargeException();
    var capacity = request.ContentLength is > 0 and <= int.MaxValue ? (int)request.ContentLength.Value : Math.Min(maxBytes, 64 * 1024);
    using var output = new MemoryStream(capacity);
    var chunk = new byte[64 * 1024];
    while (true)
    {
        var read = await request.Body.ReadAsync(chunk, cancellationToken);
        if (read == 0) break;
        if (output.Length + read > maxBytes) throw new RequestTooLargeException();
        await output.WriteAsync(chunk.AsMemory(0, read), cancellationToken);
    }
    return output.ToArray();
}

static async Task<BackendState> CheckBackendAsync(Route route)
{
    try
    {
        var uri = new Uri(route.BaseUrl);
        var port = uri.IsDefaultPort ? uri.Scheme.Equals("https", StringComparison.OrdinalIgnoreCase) ? 443 : 80 : uri.Port;
        using var client = new System.Net.Sockets.TcpClient();
        using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(2));
        await client.ConnectAsync(uri.Host, port, cts.Token);
        return new(route.Name, true);
    }
    catch { return new(route.Name, false); }
}

static bool IsRequestHeaderBlocked(string name) =>
    name.Equals("Host", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Authorization", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Cookie", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Content-Length", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("X-GitLab-Token", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("X-Mcp-User", StringComparison.OrdinalIgnoreCase) ||
    IsHopByHopHeader(name);

static bool IsHopByHopHeader(string name) =>
    name.Equals("Connection", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Keep-Alive", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Proxy-Authenticate", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Proxy-Authorization", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("TE", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Trailer", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Transfer-Encoding", StringComparison.OrdinalIgnoreCase) ||
    name.Equals("Upgrade", StringComparison.OrdinalIgnoreCase);

static McpOperation ReadMcpOperation(byte[] body)
{
    try
    {
        using var document = JsonDocument.Parse(body);
        var root = document.RootElement;
        if (root.ValueKind != JsonValueKind.Object) return new(null, null);
        var method = root.TryGetProperty("method", out var methodValue) && methodValue.ValueKind == JsonValueKind.String ? methodValue.GetString() : null;
        string? tool = null;
        if (method == "tools/call" && root.TryGetProperty("params", out var parameters) && parameters.ValueKind == JsonValueKind.Object && parameters.TryGetProperty("name", out var name) && name.ValueKind == JsonValueKind.String) tool = name.GetString();
        return new McpOperation(method, tool);
    }
    catch (JsonException) { return new(null, null); }
}

static void Audit(string decision, string user, string route, HttpRequest request, McpOperation operation, int status, DateTimeOffset started, string requestId, string? error = null)
{
    Console.WriteLine(JsonSerializer.Serialize(new
    {
        type = "mcp_access",
        decision,
        user,
        route,
        method = request.Method,
        path = request.Path.Value,
        rpcMethod = operation.Method,
        tool = operation.Tool,
        status,
        durationMs = (long)(DateTimeOffset.UtcNow - started).TotalMilliseconds,
        remoteIp = request.HttpContext.Connection.RemoteIpAddress?.ToString(),
        requestId,
        error
    }));
}

sealed class Route(string name, string baseUrl, int maxConcurrent)
{
    public string Name { get; } = name;
    public string BaseUrl { get; } = baseUrl;
    public SemaphoreSlim Slots { get; } = new(maxConcurrent, maxConcurrent);
}
sealed record McpOperation(string? Method, string? Tool);
sealed record BackendState(string Name, bool Ready);
sealed class RequestTooLargeException : Exception;
