<#
.SYNOPSIS
    Статистика промо-акции Pixie (подарочные подписки) в виде таблиц.

.DESCRIPTION
    Берёт данные из POST /admin/promo/stats сервера лицензий и показывает:
      - итог по акции: осталось из пула, выдано, активировано, купили подписку;
      - воронку по площадкам (кодам): заходы -> выдано -> активировано -> оплатили;
      - отказы по причинам (много "already_redeemed"/"ip_limit" = кто-то собирает ключи);
      - динамику по дням.

    Способы получить данные:
      1) По HTTPS (по умолчанию): нужен админ-токен в переменной окружения
            $env:PIXIE_ADMIN_TOKEN = "..."     # значение PIXIE_ADMIN_TOKEN из /opt/pixie/.env
         Токен не храните в файлах репозитория.
      2) -ViaSsh: через SSH-ключ к VPS; токен читается прямо на сервере и никуда не передаётся.

.EXAMPLE
    .\deploy\promo_stats.ps1
.EXAMPLE
    .\deploy\promo_stats.ps1 -ViaSsh -Days 30
.EXAMPLE
    .\deploy\promo_stats.ps1 -Json > stats.json
#>
[CmdletBinding()]
param(
    [int]$Days = 14,
    [switch]$ViaSsh,
    [string]$ApiBase = "https://api.pixie-ai.pro",
    [string]$SshHost = "root@157.228.135.120",
    [string]$SshKey = (Join-Path $env:USERPROFILE ".ssh\pixie_vps_ed25519"),
    [string]$FromFile,
    [switch]$Json
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$Days = [Math]::Max(1, [Math]::Min(90, $Days))

function Get-StatsJson {
    if ($FromFile) {
        return Get-Content -Raw -Encoding UTF8 $FromFile
    }
    $body = "{`"days`": $Days}"
    if ($ViaSsh) {
        # Скрипт выполняется на VPS: токен берётся из /opt/pixie/.env и не покидает сервер.
        $remote = @"
TOKEN=`$(sed -n 's/^PIXIE_ADMIN_TOKEN=//p' /opt/pixie/.env | tail -1)
curl -s --max-time 20 -X POST -H "X-Admin-Token: `$TOKEN" -H 'Content-Type: application/json' -d '$body' http://127.0.0.1:8000/admin/promo/stats
"@
        $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($remote.Replace("`r", "")))
        $knownHosts = Join-Path $env:USERPROFILE ".ssh\known_hosts"
        $out = & ssh -i $SshKey -o BatchMode=yes -o "UserKnownHostsFile=$knownHosts" $SshHost "echo $b64 | base64 -d | bash"
        if ($LASTEXITCODE -ne 0) { throw "SSH-запрос не удался (код $LASTEXITCODE)" }
        return ($out -join "`n")
    }
    if (-not $env:PIXIE_ADMIN_TOKEN) {
        throw "Задайте `$env:PIXIE_ADMIN_TOKEN (админ-токен сервера) или запустите с -ViaSsh"
    }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $resp = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$ApiBase/admin/promo/stats" `
        -Headers @{ "X-Admin-Token" = $env:PIXIE_ADMIN_TOKEN } -ContentType "application/json" -Body $body -TimeoutSec 20
    return [Text.Encoding]::UTF8.GetString($resp.RawContentStream.ToArray())
}

function Format-Pct($v) { if ($null -eq $v) { "—" } else { "{0:N1}%" -f [double]$v } }

$raw = Get-StatsJson
if ($Json) { $raw; return }
$data = $raw | ConvertFrom-Json
if ($data.detail) { throw "Сервер ответил: $($data.detail)" }

Write-Host ""
Write-Host "Статистика промо-акции Pixie  ($($data.generated_at) UTC)" -ForegroundColor Cyan

if (-not $data.pools -or $data.pools.Count -eq 0) {
    Write-Host "Акций пока нет. Создайте пул: POST /admin/promo/pool" -ForegroundColor Yellow
    return
}

foreach ($p in $data.pools) {
    $state = if (-not $p.active) { "ОСТАНОВЛЕНА вручную" } elseif ($p.remaining -le 0) { "ЗАВЕРШЕНА (пул исчерпан)" } else { "идёт" }
    Write-Host ""
    Write-Host ("Акция '{0}': {1}" -f $p.name, $state) -ForegroundColor Green
    [pscustomobject]@{
        "Осталось"         = "{0} из {1}" -f $p.remaining, $p.max_uses
        "Заходов"          = $p.views
        "Выдано"           = $p.redeemed
        "Активировали"     = $p.activated
        "Купили подписку"  = $p.paid
        "Заход→выдача"     = Format-Pct $p.view_to_redeem_pct
        "Выдача→активация" = Format-Pct $p.redeem_to_activate_pct
        "Выдача→оплата"    = Format-Pct $p.redeem_to_paid_pct
    } | Format-List | Out-Host

    [pscustomobject]@{
        "Подарок действует сейчас"   = $p.active_now
        "Истекает за 7 дней"          = $p.expiring_7d
        "Уже истёк"                   = $p.expired
    } | Format-List | Out-Host

    $codes = @($data.codes | Where-Object { $_.pool -eq $p.name })
    if ($codes.Count) {
        Write-Host "Воронка по площадкам:" -ForegroundColor Green
        $codes | Sort-Object -Property redeemed -Descending | ForEach-Object {
            [pscustomobject]@{
                "Код"         = $(if ($_.active) { $_.code } else { "$($_.code) (выкл)" })
                "Заходы"      = $_.views
                "Выдано"      = $_.redeemed
                "Актив."      = $_.activated
                "Оплатили"    = $_.paid
                "Заход→выд."  = Format-Pct $_.view_to_redeem_pct
                "Выд.→актив." = Format-Pct $_.redeem_to_activate_pct
                "Выд.→опл."   = Format-Pct $_.redeem_to_paid_pct
                "Заметка"     = $_.note
            }
        } | Format-Table -AutoSize | Out-Host
    }

    $rej = $p.rejects.PSObject.Properties
    if ($rej -and @($rej).Count) {
        Write-Host "Отказы по причинам:" -ForegroundColor Green
        $names = @{
            already_redeemed = "уже получал на этот email"; disposable_email = "одноразовый ящик";
            invalid_email = "неверный email"; ip_limit = "лимит заявок с IP"; ended = "акция закончилась";
            invalid = "код не найден/выключен"
        }
        $rej | ForEach-Object {
            [pscustomobject]@{ "Причина" = $(if ($names[$_.Name]) { $names[$_.Name] } else { $_.Name }); "Сколько" = $_.Value }
        } | Format-Table -AutoSize | Out-Host
    }
}

if ($data.daily -and $data.daily.Count) {
    Write-Host ("По дням (последние {0} дн.):" -f $Days) -ForegroundColor Green
    $data.daily | ForEach-Object {
        [pscustomobject]@{ "День" = $_.day; "Код" = $_.code; "Заходы" = $_.views; "Выдано" = $_.redeemed }
    } | Format-Table -AutoSize | Out-Host
}
