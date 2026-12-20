<#
Zet een leverancier bij Contacten in de KOZ Festival-app, of vult lege velden
van een bestaand contact aan. Bestaande gegevens worden nooit overschreven.

Gebruikt door de skill koz-offerte-verwerken na het verwerken van een offerte,
bevestiging of factuur. De sleutel staat in %USERPROFILE%\.koz\contacten.key
(en als CONTACTEN_API_KEY in Railway); dit script toont hem nooit.

Eenmalig een sleutel maken (toont hem niet, zet hem op het klembord):
  .\koz_contact.ps1 -NieuweSleutel

Voorbeeld:
  .\koz_contact.ps1 -Naam "Tentenbouw De Peel" -Waarvoor "Tent en vloer" -Email "info@voorbeeld.nl"
#>
param(
    [string]$Naam = "",
    [switch]$NieuweSleutel,
    [string]$Waarvoor = "",
    [string]$Label = "",
    [string]$Contactpersoon = "",
    [string]$Telefoon = "",
    [string]$Email = "",
    [string]$Website = "",
    [string]$Notitie = "",
    [string]$Soort = "leverancier"
)
$ErrorActionPreference = "Stop"
# Vast adres: de sleutel gaat nergens anders heen.
$Adres = "https://crew.koz-festival.nl/koppeling/contacten/"
$keyFile = Join-Path $env:USERPROFILE ".koz\contacten.key"
if ($NieuweSleutel) {
    if (Test-Path $keyFile) {
        Write-Output "Er is al een sleutel ($keyFile). Verwijder dat bestand eerst als je een nieuwe wilt."
        exit 2
    }
    $bytes = New-Object byte[] 36
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $new = [Convert]::ToBase64String($bytes).Replace("+", "A").Replace("/", "b")
    New-Item -ItemType Directory -Force (Split-Path $keyFile) | Out-Null
    Set-Content -Path $keyFile -Value $new -Encoding ascii -NoNewline
    Set-Clipboard -Value $new
    Write-Output "De sleutel is gemaakt en staat op het klembord."
    Write-Output "Plak hem in Railway bij de dienst KOZFestival als variabele CONTACTEN_API_KEY."
    exit 0
}
if (-not $Naam) {
    Write-Output "Geef een naam mee met -Naam."
    exit 2
}
if (-not (Test-Path $keyFile)) {
    Write-Output "Geen sleutel gevonden ($keyFile). Het contact is niet bijgewerkt."
    exit 2
}
$key = (Get-Content -Raw $keyFile).Trim()
$body = @{
    name = $Naam; kind = $Soort; role = $Waarvoor; label = $Label; person = $Contactpersoon
    phone = $Telefoon; email = $Email; website = $Website; note = $Notitie
} | ConvertTo-Json -Compress
try {
    $answer = Invoke-RestMethod -Method Post -Uri $Adres -TimeoutSec 20 `
        -Headers @{ Authorization = "Bearer $key" } `
        -ContentType "application/json; charset=utf-8" `
        -Body ([System.Text.Encoding]::UTF8.GetBytes($body))
    $text = switch ($answer.status) {
        "toegevoegd" { "toegevoegd aan Contacten" }
        "aangevuld" { "stond er al; aangevuld (nieuwe gegevens staan in de notitie)" }
        "ongewijzigd" { "stond er al; niets te wijzigen" }
        "mogelijk dubbel" { "niet toegevoegd: dit e-mailadres staat al bij een contact met een andere naam. Kijk het zelf na" }
        "staat bij sponsoring" { "niet toegevoegd: dit bedrijf staat al bij Sponsoring" }
        default { $answer.status }
    }
    Write-Output "Contact ${Naam}: $text."
}
catch {
    $code = $null
    if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
    $why = switch ($code) {
        400 { "de gegevens zijn niet geldig (bijvoorbeeld het telefoonnummer of e-mailadres)" }
        403 { "de sleutel klopt niet" }
        404 { "de koppeling staat nog uit (CONTACTEN_API_KEY ontbreekt in Railway)" }
        409 { "de lijst met contacten is vol" }
        429 { "te veel verzoeken; probeer het later opnieuw" }
        $null { "geen verbinding met de app" }
        default { "code $code" }
    }
    Write-Output "Contact ${Naam} is niet bijgewerkt: $why."
    exit 1
}
