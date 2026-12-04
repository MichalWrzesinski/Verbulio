using System.Net;
using System.Net.Mail;
using System.Net.Mime;
using System.Text;

namespace Verbulio.Api;

internal enum MailSubmission
{
    Accepted,
    Rejected,
    Unknown
}

internal sealed record TransactionalMail(string Recipient, string Subject, string Text, string Html);

internal sealed partial class SmtpMailSender(string username, string password, MailAddress sender,
    ILogger<SmtpMailSender> logger)
{
    private const int TimeoutMilliseconds = 10_000;

    internal static void Configure(IServiceCollection services, IConfiguration configuration)
    {
        if (!configuration.GetValue<bool>("EmailConfirmation:SendEnabled") &&
            !configuration.GetValue<bool>("PasswordReset:SendEnabled"))
        {
            return;
        }

        var username = configuration["Mail:SmtpUsername"];
        var password = configuration["Mail:SmtpPassword"];
        var sender = configuration["Mail:Sender"];
        if (string.IsNullOrWhiteSpace(username) || username.Any(char.IsWhiteSpace) ||
            string.IsNullOrWhiteSpace(password) || password.Any(char.IsWhiteSpace) ||
            !MailAddress.TryCreate(sender, out var address) || address.Address != sender)
        {
            throw new InvalidOperationException("Configure the SMTP login, password and sender address.");
        }

        services.AddSingleton(provider =>
            new SmtpMailSender(username, password, address, provider.GetRequiredService<ILogger<SmtpMailSender>>()));
    }

    internal Task<MailSubmission> SendAsync(TransactionalMail message, CancellationToken cancellationToken) =>
        SendAsync(message, (client, mail, token) => client.SendMailAsync(mail, token), cancellationToken);

    internal async Task<MailSubmission> SendAsync(TransactionalMail message,
        Func<SmtpClient, MailMessage, CancellationToken, Task> submit, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (!MailAddress.TryCreate(message.Recipient, out var recipient) || recipient.Address != message.Recipient)
        {
            return MailSubmission.Rejected;
        }

        using var client = new SmtpClient("smtp-relay.brevo.com", 2525)
        {
            EnableSsl = true,
            Timeout = TimeoutMilliseconds,
            Credentials = new NetworkCredential(username, password),
        };
        using var mail = new MailMessage
        {
            From = new MailAddress(sender.Address, "Verbulio"),
            Subject = message.Subject,
            SubjectEncoding = Encoding.UTF8,
        };
        mail.To.Add(recipient);
        mail.AlternateViews.Add(AlternateView.CreateAlternateViewFromString(message.Text, Encoding.UTF8, MediaTypeNames.Text.Plain));
        mail.AlternateViews.Add(AlternateView.CreateAlternateViewFromString(message.Html, Encoding.UTF8, MediaTypeNames.Text.Html));

        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeoutMilliseconds);
        try
        {
            await submit(client, mail, timeout.Token);
            return MailSubmission.Accepted;
        }
        catch (SmtpException error)
        {
            cancellationToken.ThrowIfCancellationRequested();
            SmtpFailure(logger, (int)error.StatusCode);
            return (int)error.StatusCode is >= 400 and < 600 ? MailSubmission.Rejected : MailSubmission.Unknown;
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            SmtpTimeout(logger);
            return MailSubmission.Unknown;
        }
    }

    [LoggerMessage(8110, LogLevel.Warning, "SMTP submission failed with status {Status}")]
    private static partial void SmtpFailure(ILogger logger, int status);

    [LoggerMessage(8111, LogLevel.Warning, "SMTP submission timed out")]
    private static partial void SmtpTimeout(ILogger logger);
}
