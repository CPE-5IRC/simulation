# Expérience C — Circulation, intentions et débit

Carte interactive locale (local) · Détail des scores (local)

La carte montre 18 villes de test sous deux pilotes. Choisir une rue et comparer les couches au même instant. Les couleurs de demande comptent des véhicules par tronçon orienté. Deux files parallèles du même sens sont regroupées. Le gris de la vitesse signale une absence de mesure. Le modèle de la carte utilise les mesures GPS des dix dernières secondes et les itinéraires avec 25 % de participation GPS et environ 12,5 % de guidage partagé. Les valeurs réelles sont affichées à des fins d’évaluation uniquement.

## Ce que l’on mesure

- **Demande actuelle** — nombre de véhicules déjà dans la simulation qui prévoient de parcourir le tronçon dans leurs trois prochains tronçons. Chaque voiture compte au plus une fois par tronçon et peut compter sur plusieurs tronçons. Ne pas additionner la carte pour estimer la population.
- **Tendance** — variation de cette demande depuis 30 s, estimée par un modèle distinct avec les observations des deux instants. Évaluation à partir de t = 60 s. Une variation nulle est la référence naïve.
- **Débit futur** — nombre d’entrées effectives sur le tronçon dans les 60 prochaines secondes, y compris les nouveaux départs. Une rue bloquée peut cumuler une demande élevée et un faible débit.
- **État de circulation** — moyenne des vitesses de tous les véhicules rapportée à la limite du tronçon, pondérée par les secondes de présence, sur les 30 s écoulées ou suivantes. Très ralenti sous 30 %, intermédiaire de 30 % à moins de 70 %, fluide à partir de 70 %. Seuils exploratoires. Les fenêtres sous 15 véhicules-secondes sont exclues de ce score. Une voiture arrêtée au rouge pendant 15 s suffit. Ce classement ne diagnostique pas à lui seul un bouchon.

## Résultats

La référence commune combine géométrie, historique des boucles et messages amont et aval. Les variantes suivantes ajoutent les données indiquées. Les erreurs absolues moyennes sont en véhicules par tronçon. Les taux indiquent la participation GPS puis le partage d’itinéraire dans la population totale.

| Variante | Demande | Variation sur 30 s | Entrées futures |
|---|---:|---:|---:|
| Référence | 6,822 | 1,932 | 2,824 |
| Ancien résumé GPS à 10 s, 25 % | 6,778 | 1,933 | 2,809 |
| Vitesse récente, 25 % | 6,782 | 1,926 | 2,809 |
| Itinéraires seuls, 12,5 % | 3,773 | 1,819 | 2,643 |
| Vitesse et intentions, 10 % / 5 % | 4,939 | 1,873 | 2,728 |
| Vitesse et intentions, 25 % / 12,5 % | 3,773 | 1,826 | 2,640 |
| Vitesse et intentions, 50 % / 25 % | 2,932 | 1,718 | 2,499 |
| Vitesse et intentions, 25 % / 25 % | 2,832 | 1,764 | 2,529 |

À 25 % / 12,5 %, le modèle améliore la demande sur 18 cartes sur 18 et le débit sur 16. À chaque instant, les 20 % de tronçons les plus demandés selon le modèle (arrondi supérieur, ex æquo répartis) concentrent 51,9 % des intentions réelles, contre 36,4 % pour la référence et 57,5 % avec un classement parfait. L’erreur sur la variation baisse de seulement 5,5 % contre la référence. Prédire systématiquement zéro variation donne 1,974. Il faut distinguer la concentration spatiale et son évolution.

| Classification avec GPS 25 % | Brier multiclasses, passé récent ↓ | Brier multiclasses, futur ↓ |
|---|---:|---:|
| Référence | 0,30566 | 0,38405 |
| Vitesse sur 10 s | 0,29954 | 0,38101 |
| Nombre de téléphones sur trois fenêtres | 0,30158 | 0,38158 |
| Vitesse sur trois fenêtres de 10 s | 0,27238 | 0,37995 |

Le score somme les écarts quadratiques des trois probabilités. La précision équilibrée passe de 73,6 % à 77,0 % sur le passé et de 63,2 % à 63,5 % sur le futur. À 25 %, au moins un téléphone est localisé sur 19,7 % des observations de tronçon avec 10 s de données. Le modèle conserve les données des feux même en l’absence de téléphone.

## Méthode et limites

- 24 villes d’apprentissage et 18 autres de test, six familles, deux pilotes par ville. Lyon reste à part. Trafic matin, soir ou mixte, 900 à 5 400 véhicules/h. Simulations de 480 s, observations toutes les 5 s entre 30 et 415 s. 103 740 observations d’apprentissage et 79 248 de test pour la demande et le débit, 73 152 de test pour la variation, 39 511 pour l’état récent et 43 250 pour l’état futur. Les fenêtres se chevauchent. Les grandes cartes pèsent plus lourd.
- Modèles à gradient boosting, paramètres fixes. La vitesse relative inclut le nombre de téléphones localisés, le ratio moyen et la fraction sous 25 % de la limite. L’historique utilise trois fenêtres disjointes. La vitesse simulée du téléphone est exacte, la position a un bruit de 5 m par coordonnée. Appariement routier avec possibilité d’abstention. L’absence de vitesse est une valeur manquante.
- Émission toutes les 10 s. Deux compteurs d’intentions, prochain tronçon puis deuxième ou troisième. Le guidage simulé connaît exactement sa progression sur son itinéraire à l’émission. Cette hypothèse optimiste est indépendante de la localisation GPS bruitée. Cohortes aléatoires emboîtées. Partage de la moitié ou de la totalité des itinéraires des participants selon la variante. Seuls les comptes agrégés entrent dans le modèle. Aucun changement de l’application ni du contrat des agents.
- Le modèle reconstruit en partie une population à partir d’un échantillon de cette même population. Le résultat sur les intentions n’est donc pas une prévision indépendante des passages. Les participants peuvent être moins représentatifs dans la réalité. Les tests de débit et de variation sont essentiels. Aucun effet sur les temps d’attente n’a été mesuré.
- SUMO a signalé deux piétons bloqués pendant la collecte. Aucune collision ni téléportation de véhicules détectée. La génération du lecteur et ses 36 vues ont été contrôlées par script, sans inspection visuelle dans un navigateur.

## Essais à programmer

**En attente.** La campagne ci-dessus ne valide que les trois prochains tronçons. Ces essais restent à faire après la définition du contrat RL. Un résultat sur la reconstruction de la demande ne suffit pas à valider un gain de circulation.

- [ ] Reprendre comme témoins les capteurs avec communication sans application, puis la pression sur les trois prochains tronçons. Garder les mêmes données de vitesse pour comparer les variantes d’itinéraire.
- [ ] Compter tous les tronçons restants de chaque guidage actif, hors tronçon courant. Compter une fois par usager et par tronçon orienté même en cas de boucle.
- [ ] Pondérer chaque contribution par `exp(-d / λ)`. Mesurer d le long du trajet restant jusqu’à la première entrée sur le tronçon. Tester λ = 250, 500 et 1 000 m sur validation, puis figer le choix. Ces valeurs sont proposées pour l’essai.
- [ ] Comparer la demande par tronçon à celle par mouvement entrant → sortant aux intersections. Ne jamais déduire une voie physique précise à partir du GPS. Comparer les comptes bruts et les comptes rapportés au nombre de voies.
- [ ] Tester le biais de participation par quartier et par profil, les itinéraires abandonnés, déviations, pertes de messages et erreurs de localisation. Séparer les taux de GPS et de guidage actif. Conserver un contrôle à 0 %.
- [ ] Sur de nouvelles villes, mesurer l’erreur absolue sur la demande et sa variation à 30 s, la part de demande concentrée sur le cinquième le plus demandé, et les entrées à 60 et 120 s. Comparer à scénarios, pilotes et graines identiques. Garder Lyon pour l’évaluation finale.
- [ ] Une fois le RL disponible, vérifier si l’agent libère utilement l’aval avant une vague de trafic. Comparer à budget et récompense identiques, sans bonus lié à la pression. Mesurer attente moyenne et p95, débit, trajets inachevés, blocages, attente piétonne et écarts entre participants et non-participants. Vérifier aussi les branches concurrentes et l’effet de l’horizon d’apprentissage.

Pour chaque essai, joindre la commande, les graines, le rapport par carte et la décision avant de cocher la ligne.

## Reproduire depuis simulation

```powershell
uv run --with scikit-learn==1.10.0 -m validation.validate_pressure
uv run --with scikit-learn==1.10.0 -m tools.pressure_map
```

L’option `--reuse` de la première commande reprend les matrices locales inchangées. Les fichiers générés sont dans `scenarios/pressure`. Les clés de résultats utilisent le taux GPS en suffixe. `route` et `both` supposent le guidage partagé par la moitié des utilisateurs, `all` par tous. `current` couvre le passé récent et `speed` le futur.
