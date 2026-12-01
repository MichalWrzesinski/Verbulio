import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { LocalPasswordResetRequest } from './local-password-reset-request';

const endpoint = '/api/v1/local-account/password-reset/request';

describe('Password reset requests', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()],
    });
  });

  afterEach(() => TestBed.inject(HttpTestingController).verify());

  function openSecureForm() {
    const fixture = TestBed.createComponent(LocalPasswordResetRequest);
    Object.defineProperty(fixture.componentInstance, 'secure', { value: true });
    fixture.detectChanges();
    const page: HTMLElement = fixture.nativeElement;
    const field = page.querySelector<HTMLInputElement>('input')!;
    const form = page.querySelector('form')!;
    const submit = () =>
      form.dispatchEvent(new SubmitEvent('submit', { bubbles: true, cancelable: true }));
    return { fixture, page, field, submit };
  }

  it('submits only a valid email once and shows the generic acknowledgement on 202', () => {
    const { fixture, page, field, submit } = openSecureForm();
    const requests = TestBed.inject(HttpTestingController);
    field.value = 'invalid';
    submit();
    requests.expectNone(endpoint);
    field.value = 'learner@example.invalid';
    submit();
    submit();

    const request = requests.expectOne({ method: 'POST', url: endpoint });
    expect(request.request.headers.get('X-Verbulio-Client')).toBe('local-learning');
    expect(request.request.body).toEqual({ email: field.value });
    expect(request.request.responseType).toBe('text');
    request.flush('Accepted', { status: 202, statusText: 'Accepted' });
    fixture.detectChanges();

    expect(page.querySelector('h1')?.textContent).toBe('Sprawdź skrzynkę');
    expect(page.textContent).not.toContain('learner@example.invalid');
    expect(page.querySelector('form')).toBeNull();
    expect(page.querySelector('a.btn[href="/logowanie"]')).toBeTruthy();
  });

  it('keeps the form available when the request is rate limited or delivery is unavailable', () => {
    const { fixture, page, field, submit } = openSecureForm();
    const requests = TestBed.inject(HttpTestingController);
    field.value = 'learner@example.invalid';
    submit();
    requests.expectOne(endpoint).flush(null, { status: 429, statusText: 'Too Many Requests' });
    fixture.detectChanges();
    expect(page.querySelector('[role=alert]')?.textContent).toContain('Za dużo prób');

    submit();
    requests.expectOne(endpoint).flush(null, { status: 503, statusText: 'Service Unavailable' });
    fixture.detectChanges();
    expect(page.querySelector('[role=alert]')?.textContent).toContain('Spróbuj ponownie');
    expect(page.querySelector<HTMLButtonElement>('button')?.disabled).toBe(false);
  });
});
