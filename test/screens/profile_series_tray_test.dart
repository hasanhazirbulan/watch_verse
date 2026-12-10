import 'package:flutter_test/flutter_test.dart';
import 'package:watch_verse/screens/profile_screen.dart';

void main() {
  test('every tracked show reaches the Series tray, in stream order', () {
    final items = seriesTrayItems([
      // Added only (no episode watched) — previously missing.
      {'id': 1399, 'name': 'Game of Thrones', 'posterPath': '/got.jpg', 'status': 'watchlist'},
      // Caught up via batch mark — previously missing too.
      {'id': 1396, 'name': 'Breaking Bad', 'posterPath': '/bb.jpg', 'status': 'completed'},
    ]);
    expect(items.map((e) => e['showId']), [1399, 1396]);
    expect(items.first, {
      'kind': 'show',
      'showId': 1399,
      'showName': 'Game of Thrones',
      'posterPath': '/got.jpg',
    });
  });

  test('tolerates missing name/poster and skips docs without an id', () {
    final items = seriesTrayItems([
      {'id': 42.0},
      {'name': 'No id'},
    ]);
    expect(items, [
      {'kind': 'show', 'showId': 42, 'showName': '', 'posterPath': ''},
    ]);
  });
}
