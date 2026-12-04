using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging.Abstractions;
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
    public void EnabledEndpointReturnsTheSameStatusRegardlessOfAdmission()
    {
        var queue = new PasswordResetQueue();
        using var services = new ServiceCollection().AddSingleton(queue).BuildServiceProvider();
        var context = new DefaultHttpContext { RequestServices = services };
        var logger = NullLogger<PasswordResetDelivery>.Instance;
        Assert.Equal(202, ((IStatusCodeHttpResult)PasswordResetDelivery.Request(
            new PasswordResetEmailRequest { Email = "fixture@example.invalid" }, context, logger)).StatusCode);

        while (queue.TrySubmit("filler@example.invalid")) { }

        Assert.Equal(202, ((IStatusCodeHttpResult)PasswordResetDelivery.Request(
            new PasswordResetEmailRequest { Email = "unknown@example.invalid" }, context, logger)).StatusCode);
        Assert.Equal(202, ((IStatusCodeHttpResult)PasswordResetDelivery.Request(
            new PasswordResetEmailRequest { Email = "fixture@example.invalid" }, context, logger)).StatusCode);
    }

    [Fact]
    public async Task MailUsesFragmentAndPreservesProviderOutcome()
    {
        var mail = new PasswordResetMail(new Uri("https://example.invalid/nowe-haslo"), (message, _) =>
        {
            Assert.Contains("https://example.invalid/nowe-haslo#token=a%26b", message.Text);
            Assert.Equal("fixture@example.invalid", message.Recipient);
            return Task.FromResult(MailSubmission.Accepted);
        });
        Assert.Equal(MailSubmission.Accepted,
            await mail.SendAsync(new PasswordResetIssue("fixture@example.invalid", "a&b"), default));
    }
}
