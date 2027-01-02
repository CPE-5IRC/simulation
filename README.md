# Tempo · Simulateur SUMO

Branche expérimentale de Quentin pour étudier la régulation des feux sur des réseaux synthétiques. Cette référence est indépendante du simulateur GPU de Mathis. Le choix du moteur produit reste ouvert.

## Générer et voir une ville

Installer [uv](https://docs.astral.sh/uv/), puis lancer depuis ce dépôt. Python 3.12 et SUMO 1.29 sont gérés par le projet.

~~~sh
uv sync --locked
uv run --locked python -m tools.city_explorer --type metropolis --cols 7 --rows 5 --interchanges 3 --seed 42 --output scenarios/visite
~~~

Ouvrir `scenarios/visite/index.html`. La carte est statique. Le fichier `config.json` permet de régénérer le scénario dans un autre dossier. Choisir un nouveau répertoire de sortie pour chaque génération.

Pour voir les véhicules et les décisions du PPO face au réactif, suivre le [guide des entraînements](https://github.com/CPE-5IRC/engine/blob/quentin/rl-training/training/README.md). La simulation native de SUMO seule ne charge aucun poids.

## Explorer le code

- [Générateur et exemples](docs/GUIDE.md) et [catalogue](docs/CATALOGUE.md) pour les carrefours, corridors, quartiers, rivières et périphériques.
- [Interface pas à pas](docs/INTERFACE.md) pour brancher un pilote Python et [pont JSON](bridge/training_bridge.py) pour le processus d’entraînement indépendant.
- [Machine à états](tempo_simulator/signals.py) et [règles](docs/SIGNALS.md) pour les conflits, l’orange, le dégagement et les traversées compatibles.
- [Boucles](tempo_simulator/sensors.py), [guidage au départ](tempo_simulator/guidance.py) et essais sur [les arrivées](docs/ARRIVEES.md), [la saturation](docs/SATURATION.md), [les données mobiles](docs/MOBILE.md) et [la pression](docs/PRESSION.md).
- [Récompense](docs/RECOMPENSE.md), [tests](tests) et [expériences de validation](validation). Lancer les modules depuis la racine, par exemple `uv run --locked python -m pytest -q`.

## Limites de comparaison

La demande, les équipements de détection et les comportements sont simulés. Le guidage utilise les observations des feux et propose une déviation au départ. Il ne garantit pas une répartition équilibrée. Une forte demande peut encore immobiliser deux intersections voisines. Un dégagement prolongé déclenche une alerte et conserve les protections. Les essais incomplets doivent rester visibles dans les résultats.

Les mesures historiques des guides dépendent de la campagne et de l’état du simulateur. Ces chiffres ne constituent pas une validation sur Lyon. Pour confronter deux moteurs, fixer d’abord le réseau, les trajets, les départs, les capteurs, les règles de sécurité et les conventions de mesure.
