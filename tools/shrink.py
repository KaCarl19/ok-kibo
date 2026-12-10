import sys, cv2
src, dst = sys.argv[1], sys.argv[2]
w = int(sys.argv[3]) if len(sys.argv) > 3 else 1280
img = cv2.imread(src)
h = round(img.shape[0] * w / img.shape[1])
cv2.imwrite(dst, cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 85])
