import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import {
  afterNextRender,
  Component,
  DestroyRef,
  ElementRef,
  inject,
  Injector,
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { accountEndpoint, accountRequestOptions } from './account-session-client';

@Component({
  selector: 'app-local-password-reset-request',
  imports: [RouterLink],
  styles: ':host { display: contents; }',
  templateUrl: './local-password-reset-request.html',
})
export class LocalPasswordResetRequest {
  private readonly http = inject(HttpClient);
  private readonly injector = inject(Injector);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');

  protected readonly secure = location.protocol === 'https:';
  protected readonly pending = signal(false);
  protected readonly accepted = signal(false);
  protected readonly error = signal('');

  constructor() {
    this.focusHeading();
  }

  protected requestLink(event: SubmitEvent, field: HTMLInputElement): void {
    event.preventDefault();
    if (!this.secure || this.pending() || this.accepted() || !field.reportValidity()) return;

    this.pending.set(true);
    this.error.set('');
    this.http
      .post(
        `${accountEndpoint}/password-reset/request`,
        { email: field.value.trim() },
        { ...accountRequestOptions, observe: 'response', responseType: 'text' },
      )
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (response) => {
          this.pending.set(false);
          if (response.status !== 202) {
            this.error.set('Nie udało się potwierdzić przyjęcia prośby. Spróbuj ponownie.');
            return;
          }
          field.value = '';
          this.accepted.set(true);
          this.focusHeading();
        },
        error: (error: unknown) => {
          this.pending.set(false);
          this.error.set(
            error instanceof HttpErrorResponse && error.status === 429
              ? 'Za dużo prób. Spróbuj ponownie za chwilę.'
              : 'Nie udało się potwierdzić przyjęcia prośby. Spróbuj ponownie.',
          );
        },
      });
  }

  private focusHeading(): void {
    afterNextRender(() => this.heading().nativeElement.focus(), { injector: this.injector });
  }
}
