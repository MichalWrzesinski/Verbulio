using System.Net.Mail;
using System.Text.Encodings.Web;
using System.Threading.Channels;
using Npgsql;

namespace Verbulio.Api;

internal sealed class PasswordResetQueue
{
    private readonly Channel<string> requests = Channel.CreateBounded<string>(new BoundedChannelOptions(64)
    {
        SingleReader = true,
        FullMode = BoundedChannelFullMode.Wait
    });

    internal bool TrySubmit(string email) => requests.Writer.TryWrite(email);

    internal IAsyncEnumerable<string> ReadAsync(CancellationToken cancellationToken) =>
        requests.Reader.ReadAllAsync(cancellationToken);
}

internal sealed class PasswordResetMail(Uri page, BrevoMailSender transport) : IDisposable
{
    internal Task<MailSubmission> SendAsync(PasswordResetIssue issue, CancellationToken cancellationToken)
    {
        var link = new UriBuilder(page) { Fragment = "token=" + Uri.EscapeDataString(issue.Token) }.Uri.AbsoluteUri;
        var safeLink = HtmlEncoder.Default.Encode(link);
        return transport.SendAsync(new TransactionalMail(issue.Email, "Ustaw nowe hasło w Verbulio",
            $"Ustaw nowe hasło w Verbulio: {link}\n\nLink jest ważny przez 30 minut.",
            $"<p><a href=\"{safeLink}\">Ustaw nowe hasło w Verbulio</a></p><p>Link jest ważny przez 30 minut.</p>"),
            cancellationToken);
    }

    public void Dispose() => transport.Dispose();
}

internal sealed class PasswordResetDelivery(PasswordResetQueue queue, PasswordResetStore store,
    PasswordResetMail mail, ILogger<PasswordResetDelivery> logger) : BackgroundService
{
    internal static void Configure(IServiceCollection services, IConfiguration configuration)
    {
        if (!configuration.GetValue<bool>("PasswordReset:SendEnabled")) return;

        var key = configuration["EmailConfirmation:BrevoApiKey"];
        var sender = configuration["EmailConfirmation:Sender"];
        if (string.IsNullOrWhiteSpace(key) || key.Any(char.IsWhiteSpace)
            || !MailAddress.TryCreate(sender, out var address) || address.Address != sender
            || !Uri.TryCreate(configuration["PasswordReset:PageUrl"], UriKind.Absolute, out var page)
            || page.Scheme != Uri.UriSchemeHttps || page.Fragment.Length != 0
            || page.Query.Length != 0 || page.UserInfo.Length != 0)
        {
            throw new InvalidOperationException("Configure the password reset HTTPS page and Brevo credentials.");
        }

        services.AddSingleton<PasswordResetQueue>();
        services.AddSingleton(_ => new PasswordResetMail(page, new BrevoMailSender(key, address.Address)));
        services.AddHostedService<PasswordResetDelivery>();
    }

    internal static IResult Request(PasswordResetEmailRequest data, HttpContext context,
        ILogger<PasswordResetDelivery> logger)
    {
        var email = data.Email?.Trim();
        if (email is null or { Length: 0 or > 254 } || email.Contains('\0'))
        {
            return Problem(400, "invalid_reset_email", "Podaj poprawny adres e-mail.");
        }

        var queue = context.RequestServices.GetService<PasswordResetQueue>();
        if (queue is null)
        {
            return Problem(503, "password_reset_delivery_unavailable", "Wysyłka linków do zmiany hasła jest chwilowo niedostępna.");
        }

        if (!queue.TrySubmit(email))
        {
            AccountSecurityEvents.PasswordResetQueueFull(logger);
        }

        return Results.Accepted();
    }

    private static IResult Problem(int status, string code, string title) =>
        Results.Problem(statusCode: status, title: title, extensions: new Dictionary<string, object?> { ["code"] = code });

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        await foreach (var email in queue.ReadAsync(stoppingToken))
        {
            try
            {
                if (await store.IssueAsync(email, stoppingToken) is { } issue &&
                    await mail.SendAsync(issue, stoppingToken) != MailSubmission.Accepted)
                {
                    AccountSecurityEvents.PasswordResetDeliveryUnconfirmed(logger);
                }
            }
            catch (NpgsqlException)
            {
                AccountSecurityEvents.PasswordResetDeliveryUnconfirmed(logger);
            }
        }
    }
}

internal sealed class PasswordResetEmailRequest
{
    public string? Email { get; init; }
}
