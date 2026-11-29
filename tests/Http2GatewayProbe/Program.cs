using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;

using var client = new HttpClient { Timeout = TimeSpan.FromSeconds(10) };
using var request = new HttpRequestMessage(HttpMethod.Post, args[0] + "/confluence/mcp")
{
    Version = new Version(2, 0),
    VersionPolicy = HttpVersionPolicy.RequestVersionExact,
    Content = JsonContent.Create(new { marker = "http2-body" })
};
request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", args[1]);
using var response = await client.SendAsync(request);
response.EnsureSuccessStatusCode();
using var envelope = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
using var payload = JsonDocument.Parse(envelope.RootElement.GetProperty("body").GetString()!);
if (payload.RootElement.GetProperty("marker").GetString() != "http2-body")
    throw new InvalidOperationException("The HTTP/2 request body was lost.");
Console.WriteLine("HTTP/2 request body preserved.");
