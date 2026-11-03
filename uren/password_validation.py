"""Django's wachtwoordregels, met uitleg in de je-vorm van de app.

De Nederlandse vertaling van Django spreekt de lezer aan met "Uw wachtwoord
mag ...". De rest van de app zegt "je"; op de pagina's voor wachtwoordherstel
stonden die twee door elkaar. De controles zelf blijven die van Django; alleen
de helpteksten zijn hier herschreven. De foutmeldingen ("Dit wachtwoord is te
kort") waren al neutraal.
"""

from django.contrib.auth import password_validation as django_validation


class UserAttributeSimilarityValidator(django_validation.UserAttributeSimilarityValidator):
    def get_help_text(self):
        return "Je wachtwoord mag niet te veel lijken op je naam, gebruikersnaam of e-mailadres."


class MinimumLengthValidator(django_validation.MinimumLengthValidator):
    def get_help_text(self):
        return f"Je wachtwoord heeft minstens {self.min_length} tekens."


class CommonPasswordValidator(django_validation.CommonPasswordValidator):
    def get_help_text(self):
        return "Kies geen veelgebruikt wachtwoord."


class NumericPasswordValidator(django_validation.NumericPasswordValidator):
    def get_help_text(self):
        return "Je wachtwoord mag niet alleen uit cijfers bestaan."
