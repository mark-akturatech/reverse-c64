// sandbox: a read of the raster register returns the declared default and is marked assumed
BasicUpstart2(start)
start:  lda $d012
        sta $fb
        rts
