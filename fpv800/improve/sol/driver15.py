from stage import sub
def make(s):
    s=sub(s,'if(width!=9&&width!=11)','if(width!=15)')
    s=sub(s,'int xs[]={0,-1,1,0,0,-1,1,-1,1,-2,2},ys[]={0,0,0,-1,1,-1,-1,1,1,0,0};',
      '''int xs[]={0,-4,4,0,0,-4,4,-4,4,-8,8,-1,1,-2,2},ys[]={0,0,0,-1,1,-1,-1,1,1,0,0,0,0,0,0};''')
    s=sub(s,'picked[2]={},far[4]={}', 'picked[6]={},far[4]={},extra[2]={}')
    s=sub(s,'int rx=bx+xs[x]', 'int rx=bx*4+xs[x]')
    s=sub(s,'rx*16+std::min', 'rx*4+std::min')
    s=sub(s,'expected.push_back(index(rx,ry));','expected.push_back(ry*224+rx);')
    s=sub(s,'if(dx>=3 && x)far[2*(dx-3)+(xs[x]>xs[p])]++;','''if(dx>8 && x){
                    if(dx==9||dx==10)extra[dx-9]++;
                    else if(dx==12||dx==16)far[2*(dx==16)+(xs[x]>xs[p])]++;
                    else return 29;
                }''')
    s=sub(s,'std::max(dx,dy)>1','std::max(dx,4*dy)>4')
    s=sub(s,'if(v!=last.at(17*expected.front()+r%17))return 25;', '''int sx=(expected.front()%224)*4,sy=expected.front()/224;
                Word prior=0;
                if(r%17==16){
                    for(int k=0;k<4;k++) {
                        int x=sx+4*k;
                        auto uv=last.at(17*index(x/16,sy)+16);
                        prior|=((uv>>((x%16)/4*16))&Word(65535))<<(k*16);
                    }
                }else{
                    int x=sx+r%17;
                    prior=last.at(17*index(x/16,sy)+x%16);
                }
                if(v!=prior)return 25;''')
    s=sub(s,'far[2]+far[3]!=offset4','far[2]+far[3]+extra[0]+extra[1]!=offset4')
    s=sub(s,r'\n",funds,omitted,picked[0]',r',%u,%u,%u,%u,%u,%u\n",funds,omitted,picked[0]')
    s=sub(s,'far[2],far[3],offset4,matched);','far[2],far[3],offset4,matched,picked[2],picked[3],picked[4],picked[5],extra[0],extra[1]);')
    return s
