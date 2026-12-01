using System.Threading.Channels;
using Npgsql;

namespace Verbulio.Api;

internal sealed class RegistrationConfirmationDelivery(
    EmailConfirmationStore store, ConfirmationMail mail, ILogger<RegistrationConfirmationDelivery> logger) : BackgroundService
{
    private readonly Channel<Guid> requests = Channel.CreateBounded<Guid>(new BoundedChannelOptions(64)
    {
        SingleReader = true,
        FullMode = BoundedChannelFullMode.Wait,
    });

    internal void Enqueue(Guid accountId)
    {
        if (!requests.Writer.TryWrite(accountId))
        {
            AccountSecurityEvents.RegistrationConfirmationQueueFull(logger);
        }
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        await foreach (var accountId in requests.Reader.ReadAllAsync(stoppingToken))
        {
            try
            {
                if (await store.IssueAsync(accountId, stoppingToken, EmailConfirmationStore.MinimumSendInterval) is { } issue &&
                    await mail.SendAsync(issue, stoppingToken) != MailSubmission.Accepted)
                {
                    AccountSecurityEvents.RegistrationConfirmationUnconfirmed(logger);
                }
            }
            catch (NpgsqlException) when (!stoppingToken.IsCancellationRequested)
            {
                AccountSecurityEvents.RegistrationConfirmationUnconfirmed(logger);
            }
        }
    }
}
