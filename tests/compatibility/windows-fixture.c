/* Self-authored Win32 fixture for Wine, Selkies input and prefix persistence. */
#include <windows.h>
#include <mmsystem.h>
#include <stdio.h>

static COLORREF color;
static char progress[MAX_PATH];
static const struct {
    char riff[4];
    DWORD size;
    char format_tag[8];
    DWORD format_size;
    WORD codec;
    WORD channels;
    DWORD sample_rate;
    DWORD byte_rate;
    WORD alignment;
    WORD bits;
    char data_tag[4];
    DWORD bytes;
    short samples[48000];
} tone = {
    "RIFF", 36 + 96000, "WAVEfmt ", 16, 1, 1, 48000, 96000, 2, 16, "data", 96000, {0}
};

static void play_tone(void) {
    static unsigned char wave[sizeof(tone)];
    CopyMemory(wave, &tone, sizeof(tone));
    for (unsigned i = 0; i < 48000; ++i) {
        short sample = i % 120 < 60 ? 3500 : -3500;
        CopyMemory(wave + 44 + i * 2, &sample, sizeof(sample));
    }
    PlaySoundA((LPCSTR)wave, NULL, SND_MEMORY | SND_ASYNC | SND_LOOP);
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM key, LPARAM lparam) {
    switch (message) {
        case WM_PAINT: {
            PAINTSTRUCT paint;
            HDC device = BeginPaint(window, &paint);
            HBRUSH fill = CreateSolidBrush(color);
            FillRect(device, &paint.rcPaint, fill);
            DeleteObject(fill);
            EndPaint(window, &paint);
            return 0;
        }
        case WM_LBUTTONDOWN:
            color = RGB(15, 220, 20);
            InvalidateRect(window, NULL, TRUE);
            SetFocus(window);
            play_tone();
            return 0;
        case WM_KEYDOWN:
            if (key == 'S') {
                FILE *save = fopen(progress, "wb");
                if (save != NULL) {
                    fputs("saved", save);
                    fclose(save);
                    color = RGB(15, 20, 225);
                    InvalidateRect(window, NULL, TRUE);
                }
            }
            return 0;
        case WM_DESTROY:
            PostQuitMessage(0);
            return 0;
        default:
            return DefWindowProcW(window, message, key, lparam);
    }
}

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR command, int show) {
    DWORD length = GetEnvironmentVariableA("APPDATA", progress, MAX_PATH);
    if (length == 0 || length >= MAX_PATH - sizeof("\\vn-stream-wine-fixture.txt")) {
        return 1;
    }
    lstrcatA(progress, "\\vn-stream-wine-fixture.txt");
    color = GetFileAttributesA(progress) == INVALID_FILE_ATTRIBUTES
        ? RGB(220, 20, 20) : RGB(15, 20, 225);
    WNDCLASSW wc = {0};
    wc.lpfnWndProc = window_proc;
    wc.hInstance = instance;
    wc.lpszClassName = L"VNStreamWineFixture";
    if (!RegisterClassW(&wc))
        return 2;
    HWND window = CreateWindowW(wc.lpszClassName, L"VN Stream Wine fixture", WS_POPUP | WS_VISIBLE,
                                0, 0, 800, 600, NULL, NULL, instance, NULL);
    if (!window)
        return 3;
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    return 0;
}
