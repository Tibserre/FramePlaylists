# Frame Playlists

**Ta Samsung The Frame ne garde qu'un seul diaporama. Frame Playlists lui en donne autant que tu veux.**

Prépare plusieurs playlists (Noël, l'été, les impressionnistes, les photos de famille) avec tes photos ou des tableaux de grands musées, et passe de l'une à l'autre en un clic. Avec le [mode serveur](docs/SERVEUR.md), tu peux même les programmer sur l'année : la télé change alors de décor toute seule. Gratuit, open source, sans compte, sans abonnement Art Store.

![L'accueil de Frame Playlists](docs/accueil.png)

## Pourquoi tu vas l'aimer

- **Plusieurs playlists, pas une seule.** La télé ne connaît qu'un diaporama à la fois ; ici tu en prépares autant que tu veux, une fois pour toutes, et tu changes de décor en un clic.
- **Des milliers de tableaux gratuits.** Explorer fouille les collections du domaine public de l'Art Institute of Chicago, de la National Gallery of Art de Washington et du Cleveland Museum of Art. Monet, Van Gogh, Hokusai : tu cherches un artiste, ou tu te laisses guider par style, époque et sujet.
- **Tes photos, sans préparation.** Glisse-les depuis Photos ou le Finder. Les photos d'iPhone (HEIC) sont converties toutes seules, au bon format pour la télé.
- **Tu vois tout d'un coup d'œil.** L'accueil montre ce qui passe sur la télé et tes playlists ; chaque playlist a sa couverture.
- **La télé se débrouille seule.** Une fois la playlist envoyée, ferme l'app, éteins le Mac : le diaporama continue.
- **Chez toi, et seulement chez toi.** L'app parle directement à la télé sur ton Wi-Fi. Pas de compte, pas de cloud, pas de pistage.

| Une playlist | Explorer les musées | Un tableau en grand |
| --- | --- | --- |
| ![Une playlist](docs/app.png) | ![La galerie Explorer](docs/explorer.png) | ![Un tableau en grand](docs/tableau.png) |

### Et si la télé changeait de décor toute seule, au fil de l'année ?

Avec le [mode serveur](docs/SERVEUR.md) (sur un Raspberry Pi, un Linux ou un Mac qui reste allumé), tu programmes ton année comme on monte un film : glisse tes playlists sur une timeline, « Hiver » de décembre à février, « Saint-Valentin » le 14 février, « Bord de mer » tout l'été. Le moment venu, la télé change toute seule.

![La programmation de l'année sur une timeline](docs/programmation.png)

## Installer

1. Télécharge le fichier **`.pkg`** de la [dernière version](https://github.com/Tibserre/FramePlaylists/releases/latest).
2. Ouvre-le avec un **clic droit > Ouvrir**, puis suis l'installeur.

L'app n'est pas notariée par Apple, d'où le clic droit. Si macOS refuse quand même, va dans **Réglages Système > Confidentialité et sécurité** et clique « Ouvrir quand même ».

**Ça ne marche pas ?** Colle cette ligne dans le Terminal, elle installe la même app :

```bash
curl -fsSL https://raw.githubusercontent.com/Tibserre/FramePlaylists/main/install.sh | bash
```

Il faut un Mac Apple Silicon sous macOS 13 ou plus récent. L'app se met ensuite à jour toute seule.

## Utiliser

1. **Crée une playlist** depuis la page Playlists et ajoute tes photos, ou pioche des tableaux dans Explorer.
2. **Clique sur « Envoyer sur la TV »** quand tu es chez toi, sur le même Wi-Fi que la télé. La première fois, accepte la demande qui s'affiche sur la télé.
3. **Choisis le rythme** : aléatoire ou dans l'ordre, d'une photo toutes les 3 minutes à une par semaine.

![L'envoi sur la TV, étape par étape](docs/envoi.png)

## Bon à savoir

- **L'envoi est lent** : la TV accepte environ une photo toutes les 5 secondes. Un envoi coupé reprend là où il s'est arrêté.
- **La TV n'affiche que la playlist envoyée.** Les autres photos de « Mes photos » sont supprimées de la télé, après confirmation. Garde tes originaux ailleurs.
- **Tes photos restent chez toi** : l'app parle directement à la TV sur ton réseau local, sans compte ni cloud. Elle ne contacte Internet que pour Explorer (les sites des musées) et pour ses mises à jour.
- **Télé introuvable, ou plusieurs Frame ?** Clique sur le voyant de la télé, en bas à gauche : l'app liste les Frame du réseau, relance la recherche, ou accepte une adresse IP saisie à la main. Si l'adresse de la télé change, l'app la retrouve seule.
- **Encore plus de tableaux avec Europeana (facultatif)** : dans Paramètres, ajoute ta clé personnelle [Europeana](https://www.europeana.eu/account/api-keys) (gratuite) pour chercher aussi au Rijksmuseum, au Mauritshuis et dans d'autres musées européens. La clé reste sur ton appareil ; elle est personnelle, ne la partage pas.
- **Sur un Raspberry Pi ou un Linux** : le [mode serveur](docs/SERVEUR.md) sert la même interface sur ton réseau local, protégée par mot de passe, et change la playlist de la télé selon les périodes que tu as programmées.
- **En français ou en anglais** : la langue se choisit dans Paramètres (par défaut, celle de ton système). *The app is also available in English: Settings > Language.*
- **Explorer ne pèse rien** : les tableaux s'affichent en aperçu et ne sont téléchargés en haute définition que si tu les ajoutes à une playlist.

## Pour aller plus loin

Développement, publication d'une version, CLI `frame-art` (changer d'images par périodes) et limites constatées sur la TV : voir [docs/TECHNIQUE.md](docs/TECHNIQUE.md).

Licence [MIT](LICENSE). Les tableaux proposés sont dans le domaine public (CC0), d'après les musées qui les publient.
