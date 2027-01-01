// The app's local, per-installation TLS key. No account password, no iCloud
// sync.
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#include <stdint.h>
#include <string.h>

static NSMutableDictionary *identity(const char *name) {
  if (!name || strlen(name) != 64 || strspn(name, "0123456789abcdef") != 64)
    return nil;
  return [@{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : @"dev.openspeaker.home.transport",
    (__bridge id)kSecAttrAccount : [NSString stringWithUTF8String:name],
    (__bridge id)kSecAttrSynchronizable : @NO
  } mutableCopy];
}
int os_home_add(const char *name, const void *key, int n) {
  @autoreleasepool {
    NSMutableDictionary *q = identity(name);
    if (!q || !key || n < 100 || n > 4096)
      return errSecParam;
    q[(__bridge id)kSecAttrLabel] = @"OpenSpeaker · 家庭音箱";
    q[(__bridge id)kSecValueData] = [NSData dataWithBytes:key
                                                   length:(NSUInteger)n];
    return SecItemAdd((__bridge CFDictionaryRef)q, NULL);
  }
}
int os_home_copy(const char *name, void *buf, int capacity) {
  @autoreleasepool {
    NSMutableDictionary *q = identity(name);
    if (!q || !buf || capacity != 4096)
      return errSecParam;
    q[(__bridge id)kSecReturnData] = @YES;
    q[(__bridge id)kSecMatchLimit] = (__bridge id)kSecMatchLimitOne;
    CFTypeRef found = NULL;
    OSStatus rc = SecItemCopyMatching((__bridge CFDictionaryRef)q, &found);
    if (rc != errSecSuccess)
      return rc;
    NSData *data = CFBridgingRelease(found);
    if (![data isKindOfClass:[NSData class]] || data.length < 100 ||
        data.length > (NSUInteger)capacity)
      return errSecDecode;
    memcpy(buf, data.bytes, data.length);
    return (int)data.length;
  }
}
