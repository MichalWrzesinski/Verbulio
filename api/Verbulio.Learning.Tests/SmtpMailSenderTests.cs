using System.Net;
using System.Net.Mail;
using System.Text;
using Microsoft.Extensions.Logging.Abstractions;
using Verbulio.Api;

namespace Verbulio.Learning.Tests;

public sealed class SmtpMailSenderTests
{
    private static readonly TransactionalMail Message = new("learner@example.invalid", "Potwierdź adres e-mail",
        "Potwierdź adres w Verbulio.", "<p>Potwierdź adres w Verbulio.</p>");

    private readonly SmtpMailSender sender = new("fixture-login", "fixture-key",
        new MailAddress("sender@example.invalid"), NullLogger<SmtpMailSender>.Instance);

    [Fact]
    public async Task SubmitsOneMessageWithStartTlsAndBothRepresentations()
    {
        var result = await sender.SendAsync(Message, (client, mail, token) =>
        {
            Assert.Equal("smtp-relay.brevo.com", client.Host);
            Assert.Equal(2525, client.Port);
            Assert.True(client.EnableSsl);
            Assert.Equal(10_000, client.Timeout);
            var credentials = Assert.IsType<NetworkCredential>(client.Credentials);
            Assert.Equal("fixture-login", credentials.UserName);
            Assert.Equal("fixture-key", credentials.Password);
            Assert.Equal("sender@example.invalid", mail.From!.Address);
            Assert.Equal(Message.Recipient, Assert.Single(mail.To).Address);
            Assert.Equal(Message.Subject, mail.Subject);
            Assert.Collection(mail.AlternateViews,
                view => AssertView(view, "text/plain", Message.Text),
                view => AssertView(view, "text/html", Message.Html));
            Assert.True(token.CanBeCanceled);
            return Task.CompletedTask;
        }, default);

        Assert.Equal(MailSubmission.Accepted, result);
    }

    [Theory]
    [InlineData(535, true)]
    [InlineData(451, true)]
    [InlineData(-1, false)]
    public async Task ClassifiesFailureWithoutRetry(int status, bool rejected)
    {
        var attempts = 0;
        var result = await sender.SendAsync(Message, (_, _, _) =>
        {
            attempts++;
            return Task.FromException(new SmtpException((SmtpStatusCode)status));
        }, default);

        Assert.Equal(rejected ? MailSubmission.Rejected : MailSubmission.Unknown, result);
        Assert.Equal(1, attempts);
    }

    [Fact]
    public async Task PropagatesCallerCancellation()
    {
        using var caller = new CancellationTokenSource();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => sender.SendAsync(Message, (_, _, token) =>
        {
            caller.Cancel();
            return Task.FromCanceled(token);
        }, caller.Token));
    }

    private static void AssertView(AlternateView view, string contentType, string expected)
    {
        Assert.Equal(contentType, view.ContentType.MediaType);
        using var reader = new StreamReader(view.ContentStream, Encoding.UTF8, leaveOpen: true);
        Assert.Equal(expected, reader.ReadToEnd());
    }
}
