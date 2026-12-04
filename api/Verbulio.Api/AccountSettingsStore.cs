using Npgsql;

namespace Verbulio.Api;

internal sealed record AccountContact(string Email, bool EmailConfirmed);
internal sealed record LearningAccess(DateTimeOffset? ConfirmationDeadline, bool Blocked);
internal sealed record LearningPreferences(bool AutoAdvance);
internal sealed record LearningPreferencesUpdate(bool? AutoAdvance);

internal sealed class AccountSettingsStore(NpgsqlDataSource dataSource, TimeProvider timeProvider)
{
    internal async Task<AccountContact?> ReadContactAsync(Guid owner, CancellationToken cancellationToken)
    {
        await using var command = dataSource.CreateCommand("SELECT email, email_confirmed_at IS NOT NULL FROM accounts WHERE id = $1");
        command.Parameters.AddWithValue(owner);
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        return await reader.ReadAsync(cancellationToken) ? new(reader.GetString(0), reader.GetBoolean(1)) : null;
    }

    internal async Task<LearningAccess?> ReadLearningAccessAsync(Guid owner, CancellationToken cancellationToken)
    {
        await using var command = dataSource.CreateCommand("""
            SELECT created_at, email_confirmed_at IS NOT NULL FROM accounts WHERE id = $1
            """);
        command.Parameters.AddWithValue(owner);
        await using var reader = await command.ExecuteReaderAsync(cancellationToken);
        if (!await reader.ReadAsync(cancellationToken)) return null;

        var deadline = reader.GetBoolean(1) ? (DateTimeOffset?)null : reader.GetFieldValue<DateTimeOffset>(0).AddDays(7);
        return new LearningAccess(deadline, deadline is { } time && timeProvider.GetUtcNow() >= time);
    }

    internal async Task<LearningPreferences?> ReadAsync(Guid owner, CancellationToken cancellationToken)
    {
        await using var command = dataSource.CreateCommand("SELECT auto_advance FROM accounts WHERE id = $1");
        command.Parameters.AddWithValue(owner);
        return await command.ExecuteScalarAsync(cancellationToken) is bool enabled ? new(enabled) : null;
    }

    internal async Task<LearningPreferences?> SaveAsync(Guid owner, bool enabled, CancellationToken cancellationToken)
    {
        await using var command = dataSource.CreateCommand("""
            UPDATE accounts SET auto_advance = $2 WHERE id = $1 RETURNING auto_advance
            """);
        command.Parameters.AddWithValue(owner);
        command.Parameters.AddWithValue(enabled);
        return await command.ExecuteScalarAsync(cancellationToken) is bool saved ? new(saved) : null;
    }
}
