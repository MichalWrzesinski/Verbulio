using System.Net;
using System.Text.Json;
using Verbulio.Api;

namespace Verbulio.Learning.Tests;

public sealed class PasswordResetDeliveryTests
{
    [Fact]
    public async Task QueueIsBoundedAndFreesCapacityAfterReading()
    {
        var queue = new PasswordResetQueue();
        for (var index = 0; index < 64; index++)
        {
            Assert.True(queue.TrySubmit("fixture@example.invalid"));
        }

        Assert.False(queue.TrySubmit("overflow@example.invalid"));
        await using var entries = queue.ReadAsync(default).GetAsyncEnumerator();
        Assert.True(await entries.MoveNextAsync());
        Assert.Equal("fixture@example.invalid", entries.Current);
        Assert.True(queue.TrySubmit("replacement@example.invalid"));
    }

    [Fact]
    public async Task MailUsesFragmentAndPreservesProviderOutcome()
    {
        using var mail = new PasswordResetMail(new Uri("https://example.invalid/nowe-haslo"),
            new BrevoMailSender("fixture-key", "sender@example.invalid", new Capture()));
        Assert.Equal(MailSubmission.Accepted,
            await mail.SendAsync(new PasswordResetIssue("fixture@example.invalid", "a&b"), default));
    }

    private sealed class Capture : HttpMessageHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,
            CancellationToken cancellationToken)
        {
            using var body = JsonDocument.Parse(await request.Content!.ReadAsStringAsync(cancellationToken));
            Assert.Contains("https://example.invalid/nowe-haslo#token=a%26b",
                body.RootElement.GetProperty("textContent").GetString());
            Assert.Equal("fixture@example.invalid", body.RootElement.GetProperty("to")[0].GetProperty("email").GetString());
            return new HttpResponseMessage(HttpStatusCode.Created);
        }
    }
}
