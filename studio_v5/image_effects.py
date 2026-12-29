import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage


def opaque(image):
    if image.mode=="RGBA":
        base=Image.new("RGBA",image.size,"white")
        return Image.alpha_composite(base,image).convert("RGB")
    return image.convert("RGB")


def preserve_alpha(result, original):
    if original.mode=="RGBA" and result.size==original.size:
        result.putalpha(original.getchannel("A"))
    return result


def mask_area(image, rect, mosaic=0, color=(0,0,0)):
    result=image.copy()
    x0,y0,x1,y1=(round(value) for value in rect)
    x0,y0,x1,y1=max(0,x0),max(0,y0),min(image.width,x1),min(image.height,y1)
    if x0>=x1 or y0>=y1:
        return result
    if mosaic:
        patch=result.crop((x0,y0,x1,y1))
        tiny=patch.resize((max(1,math.ceil(patch.width/mosaic)),max(1,math.ceil(patch.height/mosaic))),Image.Resampling.BOX)
        result.paste(tiny.resize(patch.size,Image.Resampling.NEAREST),(x0,y0))
    else:
        result.paste((*color,255) if result.mode=="RGBA" else color,(x0,y0,x1,y1))
    return result


def draw_mark(image, points, color, width, arrow=False):
    result=image.copy()
    draw=ImageDraw.Draw(result)
    color=(*color,255) if result.mode=="RGBA" else color
    if not points:
        return result
    if not arrow:
        if len(points)>1:
            draw.line(points,fill=color,width=width,joint="curve")
        radius=width/2
        for x,y in (points if len(points)==1 else (points[0],points[-1])):
            draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=color)
        return result
    start,end=np.asarray(points[0],dtype=float),np.asarray(points[-1],dtype=float)
    direction=end-start
    length=np.linalg.norm(direction)
    if length<3:
        return result
    tangent=direction/length
    normal=np.array([-tangent[1],tangent[0]])
    head=min(max(width*4,12),length*.55)
    tail=end-tangent*head
    draw.line([tuple(start),tuple(end-tangent*head*.55)],fill=color,width=width)
    draw.polygon([tuple(end),tuple(tail+normal*head*.45),tuple(tail-normal*head*.45)],fill=color)
    return result


def watermark(image, text, font, color, opacity, angle, extent):
    measure=ImageDraw.Draw(Image.new("L",(8,8)))
    x0,y0,x1,y1=measure.textbbox((0,0),text,font=font)
    if x1-x0>image.width*2:
        raise ValueError("\u6c34\u5370\u592a\u957f\uff0c\u8bf7\u51cf\u5c0f\u5b57\u53f7\u6216\u7f29\u77ed\u6587\u5b57\u3002")
    stamp=Image.new("RGBA",(x1-x0+8,y1-y0+8))
    ImageDraw.Draw(stamp).text((4-x0,4-y0),text,font=font,fill=(*color,round(255*opacity)))
    stamp=stamp.rotate(angle,Image.Resampling.BICUBIC,expand=True)
    if stamp.width>image.width or stamp.height>image.height:
        stamp.thumbnail(image.size,Image.Resampling.LANCZOS)
    layer=Image.new("RGBA",image.size)
    x,y=extent
    layer.alpha_composite(stamp,(round(x-stamp.width/2),round(y-stamp.height/2)))
    result=Image.alpha_composite(image.convert("RGBA"),layer)
    return result if image.mode=="RGBA" else result.convert("RGB")


def remove_shadow(image,strength):
    original=opaque(image)
    small=original.copy()
    small.thumbnail((570,570),Image.Resampling.LANCZOS)
    gray=np.asarray(small.convert("L"))
    rr=max(9,(min(small.size)//18)|1)
    background=ndimage.maximum_filter(gray,size=rr)
    field=Image.fromarray(background).filter(ImageFilter.GaussianBlur(rr*.62)).resize(original.size,Image.Resampling.BICUBIC)
    source=np.asarray(original,dtype=np.float32)
    light=np.maximum(np.asarray(field,dtype=np.float32),45.)
    # Estimate uneven illumination and preserve dark ink by multiplying, not lifting black.
    balanced=source*(np.clip(244/light,.90,2.9)[:,:,None])
    result=np.clip(source+(balanced-source)*strength,0,255).astype(np.uint8)
    return preserve_alpha(Image.fromarray(result),image)


def enhance_scan(image,strength):
    original=opaque(image)
    smooth=original.filter(ImageFilter.MedianFilter(3))
    luminance=smooth.convert("L")
    data=np.asarray(luminance)
    low,high=np.percentile(data,[1.5,98.5])
    if high-low>=25:
        table=[round(255*max(0,min(1,(i-low)/(high-low)))) for i in range(256)]
        y=smooth.convert("YCbCr").split()
        smooth=Image.merge("YCbCr",(y[0].point(table),y[1],y[2])).convert("RGB")
    sharp=smooth.filter(ImageFilter.UnsharpMask(radius=1.15,percent=115,threshold=4))
    return preserve_alpha(Image.blend(original,sharp,strength),image)


def order_corners(points):
    corners=np.asarray(points,dtype=float)
    if corners.shape!=(4,2) or not np.isfinite(corners).all():
        raise ValueError("\u8bf7\u63d0\u4f9b\u56db\u4e2a\u6709\u6548\u7684\u89d2\u70b9\u3002")
    center=corners.mean(axis=0)
    corners=corners[np.argsort(np.arctan2(corners[:,1]-center[1],corners[:,0]-center[0]))]
    corners=np.roll(corners,-int(np.argmin(corners.sum(axis=1))),axis=0)
    edges=np.roll(corners,-1,axis=0)-corners
    turns=edges[:,0]*np.roll(edges[:,1],-1)-edges[:,1]*np.roll(edges[:,0],-1)
    if not np.all(turns>8):
        raise ValueError("\u56db\u89d2\u6ca1\u6709\u56f4\u6210\u6709\u6548\u9875\u9762\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u3002")
    return corners


def detect_paper(image):
    thumb=opaque(image).convert("L")
    thumb.thumbnail((540,540),Image.Resampling.LANCZOS)
    gray=np.asarray(thumb,dtype=float)
    if np.percentile(gray,85)-np.percentile(gray,12)<40:
        return None
    bright=np.percentile(gray,85)
    dark=np.percentile(gray,12)
    binary=gray>dark+(bright-dark)*.62
    solid=ndimage.binary_fill_holes(ndimage.binary_closing(binary,iterations=2))
    labels,count=ndimage.label(solid)
    if not count:
        return None
    counts=np.bincount(labels.ravel())
    counts[0]=0
    index=int(np.argmax(counts))
    if not (.16*gray.size<=counts[index]<=.93*gray.size):
        return None
    yy,xx=np.where(labels==index)
    pt=np.column_stack((xx,yy))
    corners=[pt[np.argmin(xx+yy)],pt[np.argmax(xx-yy)],pt[np.argmax(xx+yy)],pt[np.argmin(xx-yy)]]
    try:
        corners=order_corners(corners).copy()
    except ValueError:
        return None
    w,h=thumb.size
    corners*=np.array([image.width/w,image.height/h])
    return [tuple(point) for point in corners]


def rectify(image,points):
    corners=order_corners(points)
    top,right,bottom,left=map(np.linalg.norm,np.roll(corners,-1,axis=0)-corners)
    w=max(1,round(max(top,bottom)))
    h=max(1,round(max(left,right)))
    if min(w,h)<16:
        raise ValueError("\u9009\u4e2d\u7684\u9875\u9762\u592a\u5c0f\u3002")
    factor=min(1,3600/max(w,h))
    w,h=round(w*factor),round(h*factor)
    target=[(0,0),(w-1,0),(w-1,h-1),(0,h-1)]
    rows=[]
    values=[]
    for (x,y),(u,v) in zip(target,corners):
        rows.extend(([x,y,1,0,0,0,-u*x,-u*y],[0,0,0,x,y,1,-v*x,-v*y]))
        values.extend((u,v))
    coefficients=np.linalg.solve(rows,values)
    color=(255,255,255,0) if image.mode=="RGBA" else "white"
    return image.transform((w,h),Image.Transform.PERSPECTIVE,coefficients,Image.Resampling.BICUBIC,fillcolor=color)


def descreen(image,strength):
    # Find narrow, symmetric frequency peaks on a bounded grayscale preview.
    original=opaque(image)
    estimator=original.convert("L")
    estimator.thumbnail((800,800),Image.Resampling.LANCZOS)
    sh,sw=np.asarray(estimator).shape
    if min(sw,sh)<24:
        return image.copy(),0
    preview=np.asarray(estimator,dtype=np.float32)
    window=np.hanning(sh)[:,None]*np.hanning(sw)[None,:]
    mag=np.fft.fftshift(np.abs(np.fft.fft2((preview-preview.mean())*window)))
    log=np.log1p(mag)
    residual=log-ndimage.gaussian_filter(log,2.4)
    yy,xx=np.ogrid[:sh,:sw]
    distance=((yy-sh//2)/sh)**2+((xx-sw//2)/sw)**2
    available=(distance>.025**2)&(distance<.46**2)
    local=residual==ndimage.maximum_filter(residual,5)
    peaks=np.argwhere(available & local & (residual>2.25) & (mag>np.percentile(mag[available],99.82)))
    chosen=[]
    for y,x in sorted(peaks,key=lambda pt:residual[*pt],reverse=True):
        fy,fx=(y-sh//2)/sh,(x-sw//2)/sw
        if fy<0 or (fy==0 and fx<0):
            continue
        if all(math.hypot(fy-a,fx-b)>.012 for a,b in chosen):
            chosen.append((fy,fx))
        if len(chosen)>=5:
            break
    if not chosen:
        return image.copy(),0
    working=original.copy()
    working.thumbnail((2700,2700),Image.Resampling.LANCZOS)
    source=np.asarray(working,dtype=np.float32)
    h,w=source.shape[:2]
    yy=np.fft.fftfreq(h)[:,None]
    xx=np.fft.rfftfreq(w)[None,:]
    weights=np.ones((h,w//2+1),dtype=np.float32)
    spread_y=.0045*sh/h
    spread_x=.0045*sw/w
    for fy,fx in chosen:
        fy*=sh/h
        fx*=sw/w
        for sign in (-1,1):
            ydist=np.minimum(abs(yy-fy*sign),1-abs(yy-fy*sign))
            xdist=np.minimum(abs(xx-fx*sign),1-abs(xx-fx*sign))
            notch=np.exp(-.5*((ydist/spread_y)**2+(xdist/spread_x)**2))
            weights*=1-strength*.98*notch
    corrected=[]
    for channel in range(3):
        raw=source[:,:,channel]
        new=np.fft.irfft2(np.fft.rfft2(raw)*weights,s=raw.shape)
        corrected.append((new-raw).astype(np.float32))
    base=np.asarray(original,dtype=np.float32)
    for i,channel in enumerate(corrected):
        correction=np.asarray(Image.fromarray(channel).resize(original.size,Image.Resampling.BICUBIC))
        base[:,:,i]+=correction
    result=Image.fromarray(np.clip(base,0,255).astype(np.uint8))
    return preserve_alpha(result,image),len(chosen)
