# Frame Playlists

Des playlists de photos pour ta **Samsung The Frame**, depuis ton Mac.
Tu composes tes playlists, tu cliques sur « Envoyer sur la TV », et la télé les fait défiler toute seule.

![L'app Frame Playlists](docs/app.png)

## Installer

Colle cette ligne dans le Terminal :

```bash
curl -fsSL https://raw.githubusercontent.com/Tibserre/FramePlaylists/main/install.sh | bash
```

Tu préfères un installeur ? Prends le `.pkg` sur la page
[Releases](https://github.com/Tibserre/FramePlaylists/releases/latest). macOS le bloque au premier
double-clic (l'app n'est pas notariée par Apple) : fais **clic droit > Ouvrir**.

Il faut un Mac Apple Silicon sous macOS 13 ou plus récent. L'app se met ensuite à jour toute seule.

## Utiliser

1. **Crée une playlist** et glisse tes photos dedans, depuis Photos ou le Finder. Les photos d'iPhone (HEIC) passent.
2. **Envoie sur la TV** quand tu es chez toi, sur le même Wi-Fi. La première fois, accepte la demande qui s'affiche sur la télé.
3. **Choisis le rythme** au moment d'envoyer : aléatoire ou dans l'ordre, de 3 minutes à 1 semaine par photo.

Ensuite tu peux fermer l'app et éteindre le Mac : la TV tourne seule.

| Ajout de photos | Envoi sur la TV |
| --- | --- |
| ![Import des photos](docs/import.png) | ![Envoi sur la TV](docs/envoi.png) |

## Bon à savoir

- **L'envoi est lent** : la TV accepte environ une photo toutes les 5 secondes. Un envoi coupé reprend là où il s'est arrêté.
- **La TV n'affiche que la playlist envoyée.** Les autres photos de « Mes photos » sont supprimées de la télé, après confirmation. Garde tes originaux ailleurs.
- **Rien ne sort de chez toi** : l'app parle directement à la TV sur ton réseau local, sans compte ni cloud.

## Pour aller plus loin

Développement, publication d'une version, CLI `frame-art` (changer d'images par périodes) et limites
constatées sur la TV : voir [docs/TECHNIQUE.md](docs/TECHNIQUE.md).

Licence [MIT](LICENSE).
